"""What one stored УПД scan says, before the purchasing registry is asked (owner 26.10.2026).

`read_scan` picks the reader. With a model key — the ERP's document reader (`app.shared.doc_reader`, Витя 26.10.2026:
our parser and Артемий's «становятся одним целым»): an electronic PDF (a real text layer) in ONE text call, a scan page
by page in parallel; the pages merged and checked (`closing.closing_doc`) and the warehouse's part taken
(`receipt_llm.reading_header` / `reading_lines`); a page no model read — tesseract; the model not answering a text
layer — the text layer's rules, as before. Without a key — a PDF text layer that gives the header is read by rules,
anything else by tesseract. The rules know the row of a printed form, not of a text layer: a text layer that
gave a header and no rows gets its rows from tesseract over the drawn pages.

A person waits for the answer, four minutes at most, so everything is counted from the start of the reading: the models
stop at PLAN.total, the programs (drawing, tesseract) at PROGRAMS_UNTIL — what was read by then is the answer. A text no
model answered in time or in form is read page by page (`doc_reader.reader`).

Why a part was not read is kept with the reading as codes (`causes`, 26.12.2026) and said in Russian (`REASONS`): «модель
не ответила» only when a model was asked. The service's own words are never kept. A reading without causes is stored
exactly as before.

The reading is kept with the file (`warehouse_receipt_files.recognition`) with the model's own answer per page
(`pages`), so a УПД scanned sheet by sheet is merged from the stored readings (`merge_readings`: the pages re-merged
and re-checked as one document), never read again, and the purchasing registry takes the money, the basis and the
payments from the same answer (`app.workflows.receipt_upd_registry`). A reading kept before 26.10.2026 has no pages and
still loads.

Pure apart from the programs and the HTTP calls of the readers it calls."""

from __future__ import annotations

import json
import re
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

from app.shared.doc_reader import closing
from app.shared.doc_reader import reader as doc_reader
from app.shared.doc_reader.pages import PAGES, PROGRAM_FAILED, PROGRAM_MISSING, PROGRAM_TIMEOUT, PictureTooLarge
from app.shared.doc_reader.transport import (
    BAD_ANSWER,
    EMPTY_ANSWER,
    FALLBACK,
    MAIN,
    NO_CALLS,
    NO_CONNECTION,
    NO_TIME,
    NOT_JSON,
    READ,
    TIMEOUT,
    Cause,
    Plan,
)
from app.shared.pdf_text import PdfLimitExceeded, pdf_text, undecoded_where

from . import receipt_llm, receipt_ocr
from .item_types import ITEM_TYPES_CANON
from .receipt_scan import (
    NO_TEXT,
    OCR_MISSING,
    PARTLY,
    RECOGNISED_KINDS,
    TOO_HEAVY,
    RecognisedUpd,
    parse_upd_text,
    recognise_upd_text,
)
from .upd_lines import UpdLine, check_answer, expected_rows, parse_upd_lines

MODEL_FAILED = "Модель распознавания не ответила: {why}"
MODEL_WRONG = "Ответ модели распознавания не прочитан: {why}"
SPARE = " — скан прочитан запасным способом, сверьте строки"
PAGES_FAILED = "Модель не прочитала стр. {pages} ({why}) — они прочитаны запасным способом, сверьте их строки"
PAGES_LOST = "Стр. {pages} не прочитаны ({why}; на запасной способ не хватило времени) — сверьте их с документом"
NO_HEADER = "Шапка не распознана — заполните вручную"
KEPT_OLD = "Прочитать заново лучше не получилось ({why}) — показано прежнее чтение"
FEWER_ROWS = "Прочитано заново: строк теперь {now}, было {before} — сверьте с документом"
OLD_HEADER = "Строки прочитаны заново, шапка — из прежнего чтения"
# Who tried, besides the MAIN and FALLBACK models (`Cause.by`).
TEXT, PICTURES, TESSERACT, SERVER = "text", "pictures", "tesseract", "server"
NOT_ASKED = (NO_TIME, NO_CALLS)  # the model was not even called
REASONS = {
    TIMEOUT: "время ответа вышло", NO_CONNECTION: "нет связи с сервисом распознавания", NO_TIME: "время на документ вышло",
    NO_CALLS: "запросы на документ кончились",
    NOT_JSON: "ответ не по форме", EMPTY_ANSWER: "пустой ответ", BAD_ANSWER: "ответ сервиса не читается",
    "nothing_found": "модель не нашла ни шапки, ни строк",
    "no_rows": "в тексте PDF не нашлось строк таблицы", "text_too_heavy": "текст PDF слишком велик для разбора",
    "text_damaged": "текст PDF повреждён", "no_pages": "страницы файла не удалось показать картинкой",
    "file_damaged": "файл PDF повреждён", "file_locked": "PDF закрыт паролем",
    "picture_too_large": "картинка слишком большая", "picture_damaged": "картинка не открывается",
    "unsupported_type": "файл не PDF, JPG или PNG", "ocr_empty": "на картинке не нашлось текста УПД",
    PROGRAM_MISSING: "на сервере нет программы чтения", PROGRAM_FAILED: "программа чтения не справилась с файлом",
    PROGRAM_TIMEOUT: "программа чтения не уложилась в 60 с", READ: "прочитала запасная модель", "crashed": "ошибка сервера при чтении",
}
# What of a file nobody read: only its first pages were drawn (PAGES at most) — «first_10_of_23»; some page was not —
# «without_3.7_of_9»; only the start of a long text was sent — «text_60000_of_75000».
_LEFT_OUT = re.compile(r"(first|without|text)_([\d.]+)_of_(\d+)")
REST = "{why} — остальное сверьте с документом"
_HTTP = {401: "ключ не принят", 402: "закончились деньги на счёте", 403: "доступ закрыт", 429: "слишком много запросов"}
CHECK_ROWS = "Проверьте количество: {rows} — кол-во × цена не равно сумме или прочитано не всё"
NO_MONEY = "Цены или суммы не прочитаны ни в одной строке — сверьте количество каждой с документом"
TEXT_ENGINE = "текст PDF"
PLAN = Plan()  # the models: 200 s of the 240 the screen waits (`RECOGNISE_WAIT_MS`), 30 requests
PROGRAMS_UNTIL = 220.0  # the rest is for the registries the answer is made from
DRAWN_IN = 100.0  # drawing the pages and turning them upright takes no more of the models' time
_HEADER = ("supplier", "inn", "upd_number", "upd_date", "invoice_number", "invoice_date", "prd_number", "prd_date")


@dataclass(frozen=True)
class ScanReading:
    found: RecognisedUpd
    lines: tuple[UpdLine, ...] = ()
    note: str = ""  # the header's note: «» found, PARTLY, NO_TEXT, OCR_MISSING, TOO_HEAVY
    warning: str = ""  # how the reading fell back, added to the note on the screen
    engine: str = ""  # «текст PDF», the model(s), «tesseract»
    # The document reader's answer per page (one entry for a text reading; None — a page no model read): what the
    # registry's money and links come from and what a merge of sheets re-checks. () — no model reading.
    pages: tuple[dict | None, ...] = ()
    # What the document's own arithmetic says to check before accepting (`closing`), shown with the note.
    checks: tuple[str, ...] = ()
    missing: str = ""  # «В документе 12 строк / 1 234,00 ₽, прочитано 11 / 1 100,00 ₽ — …», shown above the table
    # Where the PDF's text, when the reading was made from it, has codes without a character: «стр. 1, 2», of a merge
    # «лист 2, стр. 1».
    undecoded: str = ""
    # Why a part was not read by the one who should have (codes, `REASONS`); () — nothing failed.
    causes: tuple[Cause, ...] = ()
    # Of a merge: the sheets that are no УПД, or may be none, in words for the screen (`merge_sheets`); «» — all are.
    strangers: str = ""

    @property
    def complete(self) -> bool:
        """Every page of the file was read by the model."""
        return bool(self.pages) and all(isinstance(page, dict) for page in self.pages)

    @property
    def failed(self) -> bool:
        """Something was not read as it should be; pages nobody looked at — whatever the read ones gave."""
        return bool(self.causes) and (bool(_left(self.causes)) or not (self.complete and (self.lines or not self.found.empty)))


def _unread(reading: ScanReading) -> frozenset[int]:
    """The pages of the file its reading left out (0 — the end of a long text). A sheet's own pages of a merge are not
    counted: then the merged reading passes for one that saw them."""
    pages: set[int] = set()
    for cause in reading.causes:
        if cause.page == 0 and (left := _LEFT_OUT.fullmatch(cause.code)):
            if left[1] == "first":
                pages.update(range(int(left[2]) + 1, int(left[3]) + 1))
            else:
                pages.update(map(int, left[2].split(".")) if left[1] == "without" else (0,))
    return frozenset(pages)


def _why_old_stays(old: ScanReading, new: ScanReading) -> str:
    """«» — the new reading of the same file is not worse. An old record says itself how whole it is (`complete`, its
    rows): one without causes may be anything. A reading that saw fewer pages never takes the place of rows that may stand
    on the others (sheets of a merge beyond the drawn ten)."""
    said = why(new.causes) or "прочитано меньше, чем было"
    if not new.lines:
        return said if old.lines or new.found.empty and not old.found.empty else ""
    if not old.lines:
        return ""
    if _unread(new) - _unread(old):
        return said
    whole = lambda reading: reading.complete and not _left(reading.causes)  # noqa: E731
    fewer = len(new.lines) < len(old.lines)
    if whole(new):
        return f"строк стало меньше: {len(new.lines)}, было {len(old.lines)}" if fewer and whole(old) else ""
    return said if whole(old) or fewer else ""


def better_reading(old: ScanReading, new: ScanReading) -> tuple[ScanReading, str]:
    """Two readings of one file: (the one to keep — `old` itself, or the new one —, what the note says of the choice). Rows
    read without a header keep the header that was read before."""
    if stays := _why_old_stays(old, new):
        return old, KEPT_OLD.format(why=stays)
    said = []
    if len(new.lines) < len(old.lines):
        said.append(FEWER_ROWS.format(now=len(new.lines), before=len(old.lines)))
    if new.lines and new.found.empty and not old.found.empty:
        new = replace(new, found=old.found, note=header_note(old.found, new.lines))
        said.append(OLD_HEADER)
    return new, ". ".join(said)


def reason(cause: Cause) -> str:
    """The cause in Russian, short, without a dot."""
    if cause.code.startswith("http_") and cause.code[5:].isdigit():
        status = int(cause.code[5:])
        said = _HTTP.get(status) or ("сервис распознавания неисправен" if status >= 500 else "сервис отклонил запрос")
        return f"{said}, код {status}"
    if left := _LEFT_OUT.fullmatch(cause.code):
        if left[1] == "without":
            return f"не прочитаны стр. {left[2].replace('.', ', ')} из {left[3]}"
        if left[1] == "text":
            return f"прочитано начало текста: {int(left[2]) * 100 // int(left[3])} % длинного документа"
        if left[2] == "1":
            return f"прочитана первая страница из {left[3]}"
        return f"прочитаны первые {left[2]} {'страницы' if left[2] in ('2', '3', '4') else 'страниц'} из {left[3]}"
    return REASONS.get(cause.code, REASONS["crashed"])


def _left(causes: Sequence[Cause]) -> tuple[Cause, ...]:
    """The causes that say a part of the document was left out."""
    return tuple(cause for cause in causes if _LEFT_OUT.fullmatch(cause.code))


def _unanswered(causes: Sequence[Cause]) -> tuple[Cause, ...]:
    """Without what the models failed with before one of them answered: that part is read. What is said of the answer
    itself («nothing_found») comes after it and stays."""
    answered = {cause.page: place for place, cause in enumerate(causes) if cause.code == READ}
    return tuple(cause for place, cause in enumerate(causes)
                 if cause.by not in (MAIN, FALLBACK) or place > answered.get(cause.page, -1))


def why(causes: Sequence[Cause]) -> str:
    """What stopped the reading, in one phrase: the last word of the main model and of the fallback one; no model was
    asked — the first other cause; pages left out — last."""
    causes = _unanswered(causes)
    left = _left(causes)
    stopped = _stopped([cause for cause in causes if cause not in left])
    return "; ".join(filter(None, (stopped, reason(left[0]) if left else "")))


def _stopped(causes: Sequence[Cause]) -> str:
    said: dict[str, str] = {}
    for cause in causes:
        if cause.by in (MAIN, FALLBACK) and (cause.code not in NOT_ASKED or cause.by not in said):
            said[cause.by] = reason(cause)
    if len(set(said.values())) > 1:
        return f"основная — {said[MAIN]}; запасная — {said[FALLBACK]}"
    return next(iter(said.values()), "") or (reason(causes[0]) if causes else "")


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]


def _warning(causes: Sequence[Cause], read: bool) -> str:
    """How the reading fell back and what it left out, for the storekeeper; «» — nothing. `read` — the spare way gave
    something. «Модель не ответила» is said only of a model that was asked."""
    causes = _unanswered(causes)
    left = _left(causes)
    causes = [cause for cause in causes if cause not in left]
    said = []
    if causes:
        asked = [cause for cause in causes if cause.by in (MAIN, FALLBACK) and cause.code not in NOT_ASKED]
        text = _stopped(causes)
        wrong = all(cause.code in (NOT_JSON, EMPTY_ANSWER) for cause in asked)
        said.append(((MODEL_WRONG if wrong else MODEL_FAILED).format(why=text) if asked else _sentence(text)) + (SPARE if read else ""))
    if left:
        said.append(_sentence(REST.format(why=reason(left[0]))))
    return ". ".join(said)


def failure(reading: ScanReading) -> dict | None:
    """What the API says of a reading that is not whole: `{reason, causes: [{code, by, page, reason}]}`; None — it is."""
    causes = _unanswered(reading.causes)
    if not reading.failed or not causes:
        return None
    return {"reason": why(causes), "causes": [
        {"code": cause.code, "by": cause.by, "page": cause.page, "reason": reason(cause)} for cause in causes]}


def header_note(found: RecognisedUpd, lines: Sequence[UpdLine] = ()) -> str:
    if found.empty:
        return NO_HEADER if lines else NO_TEXT
    return "" if found.supplier and found.upd_number and found.upd_date else PARTLY


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def _rows_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} строка"
    return f"{count} строки" if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else f"{count} строк"


def missing_text(numbers: Sequence[str], total: float | None = None, rows_total: float | None = None) -> str:
    """The document against what was read of it: more rows by their «№ п/п» (`numbers`), another total with VAT than
    the rows give. «» — nothing is missing."""
    rows = expected_rows(numbers)
    money = total is not None and rows_total is not None and closing.totals_differ(rows_total, total)
    if not rows and not money:
        return ""
    document = " / ".join(filter(None, (_rows_word(rows) if rows else "", _money(total) if money else "")))
    read = " / ".join(filter(None, (str(len(numbers)) if rows else _rows_word(len(numbers)), _money(rows_total) if money else "")))
    advice = "недостающие строки сверьте с документом" if rows else "сверьте строки и количества с документом"
    return f"В документе {document}, прочитано {read} — {advice}"


def with_money_note(missing: str, unread: bool) -> str:
    return ". ".join(part for part in (missing, NO_MONEY if unread else "") if part)


def _checks(lines: Sequence[UpdLine]) -> tuple[str, ...]:
    note = check_note(sum(bool(line.check) for line in lines))
    return (note,) if note else ()


def _missing(lines: Sequence[UpdLine]) -> str:
    """…of a reading without the model: its rows say themselves whether a price and a sum were read."""
    return with_money_note(missing_text([line.number for line in lines]), bool(lines) and all(line.unpriced for line in lines))


def check_note(count: int) -> str:
    """The remark about the rows to check; «» — none. How many, not which: they are marked in the table, whose own numbers
    differ from the document's and from the scan's (a row missed, rows typed before the scan)."""
    return CHECK_ROWS.format(rows=_rows_word(count)) if count else ""


def _text_layer(content: bytes) -> ScanReading | None:
    try:
        text = pdf_text(content)
    except PdfLimitExceeded:
        return None
    found = parse_upd_text(text)
    if found.empty:
        return None
    lines = tuple(parse_upd_lines(text))
    return ScanReading(found, lines, header_note(found), "", TEXT_ENGINE, checks=_checks(lines), missing=_missing(lines))


def _spare_text(content: bytes, causes: Sequence[Cause], read: Callable[[], tuple[str, tuple[Cause, ...]]]) -> ScanReading | None:
    """An electronic PDF without a model: the header by the rules of its text layer; its rows by them too, else those
    tesseract finds on the drawn pages (`read` — their text and what of them was left out). None — the text layer gives no
    header."""
    spare = _text_layer(content)
    if spare is None:
        return None
    if not spare.lines:
        with receipt_ocr.watch() as problems:
            text, left = read()
        causes = (*causes, *left)
        if rows := tuple(parse_upd_lines(text)):
            spare = replace(spare, lines=rows, engine=f"{TEXT_ENGINE} · tesseract", checks=_checks(rows), missing=_missing(rows))
        else:
            causes = tuple(dict.fromkeys((*causes, Cause("no_rows", TEXT), *(cause for cause in _told(problems) if cause.code != NO_TIME or not left))))
    return replace(spare, warning=_warning(causes, bool(spare.lines)), causes=tuple(causes))


def _pages_left(content: bytes, read: Sequence[int]) -> tuple[Cause, ...]:
    """The pages of a PDF nobody saw: `read` — the numbers of those that were seen. () — all of them, or it is no PDF."""
    if b"%PDF" not in content[:1024]:
        return ()
    from pypdf import PdfReader  # only where the pages were drawn

    try:
        count = len(PdfReader(BytesIO(content)).pages)
    except Exception:  # noqa: BLE001 — pypdf raises many types; the drawn pages are read all the same
        return ()
    missing = sorted(set(range(1, count + 1)) - set(read))
    if not missing or not read:
        return ()
    if missing[0] == len(set(read)) + 1:  # the first ones, one after another
        return (Cause(f"first_{len(set(read))}_of_{count}", PICTURES),)
    return (Cause(f"without_{'.'.join(map(str, missing[:20]))}_of_{count}", PICTURES),)


def _late(numbers: Sequence[int]) -> tuple[Cause, ...]:
    return tuple(Cause(NO_TIME, TESSERACT, number) for number in numbers)


def _told(problems: Sequence[tuple[str, str]]) -> tuple[Cause, ...]:
    """What the programs said (`pages.watch`), each once."""
    return tuple(dict.fromkeys(Cause(code, PICTURES if program.startswith("pdf") else TESSERACT) for program, code in problems))


def _undrawn(content: bytes, kind: str | None, problems: Sequence[tuple[str, str]]) -> tuple[Cause, ...]:
    """Why a file gave no page picture: the program is not there or ran out of time, else what is wrong with the file."""
    told = tuple(cause for cause in _told(problems) if cause.by == PICTURES)
    if kind == "application/pdf" and not any(cause.code in (PROGRAM_MISSING, PROGRAM_TIMEOUT) for cause in told):
        from pypdf import PdfReader  # only a file that could not be drawn needs it

        try:
            opened = PdfReader(BytesIO(content))
            if opened.is_encrypted and not opened.decrypt(""):
                return (Cause("file_locked", PICTURES),)
            len(opened.pages)
        except Exception:  # noqa: BLE001 — pypdf raises many types on damaged files
            return (Cause("file_damaged", PICTURES),)
    return told or (Cause("no_pages", PICTURES),)


def model_view(pages: Sequence[dict | None], types: Sequence[str] = ITEM_TYPES_CANON, engine: str = "") -> ScanReading:
    """The warehouse's part of the reader's pages: the document merged and checked, its header and rows for the
    delivery screen; the pages kept. The rows are kept whatever kind the model gave the document (OTHER too): the
    storekeeper sees what was read."""
    doc = closing.closing_doc(pages, keep_lines=True)
    found = receipt_llm.reading_header(doc)
    lines = tuple(receipt_llm.reading_lines(doc, types))
    missing = missing_text([line.number for line in lines], doc.total_gross, doc.rows_gross)
    missing = with_money_note(missing, closing.money_unread(doc.kind, doc.lines))
    causes = () if lines or not found.empty else (Cause("nothing_found", MAIN),)
    return ScanReading(found, lines, header_note(found, lines), "", engine, tuple(pages), _checks(lines), missing, causes=causes)


def _model_reading(content: bytes, kind: str, config: receipt_llm.LlmConfig,
                   types: Sequence[str] = ITEM_TYPES_CANON) -> tuple[ScanReading | None, tuple[Cause, ...]]:
    """The file through the document reader: a text layer in one call (no answer in time — its pages), else the upright
    pages in parallel; a page no model read — tesseract, while there is time. (None, why) — the model read nothing of a
    text layer, or there are no page pictures: the caller falls back as before."""
    text, stopped = doc_reader.text_layer_or_why(content) if kind == "application/pdf" else ("", "")
    early = [Cause(stopped, TEXT)] if stopped else []
    with tempfile.TemporaryDirectory(prefix="erp-upd-") as temporary, receipt_ocr.watch() as problems:
        images: list[Path] = []

        def pictures() -> list[bytes]:
            with receipt_ocr.until(time.monotonic() + DRAWN_IN):
                return drawn_pages()

        def drawn_pages() -> list[bytes]:
            jpegs = []
            try:
                drawn = receipt_ocr.page_images(content, kind, Path(temporary))
            except receipt_ocr.OcrUnavailable:
                return []  # heard by the watch
            except PictureTooLarge:
                early.append(Cause("picture_too_large", PICTURES))
                return []
            for image in drawn:
                try:  # the pages of an electronic document stand upright; one nobody had time to turn is not read
                    jpegs.append(receipt_llm.page_jpeg(image, 0 if text else receipt_ocr.page_turn(image)))
                except (OSError, SyntaxError):  # a broken picture, or a page cut off by the time; SyntaxError — Pillow's PNG
                    continue
                images.append(image)
            if drawn and not images:
                early.append(Cause(NO_TIME if receipt_ocr.time_left() <= 0 else "picture_damaged", PICTURES))
            return jpegs

        reading = doc_reader.read_closing(config, text=text, pictures=pictures, types=types, plan=PLAN, clock=time.monotonic)
        numbers = [receipt_ocr.page_number(image) for image in images]
        causes = (*early, *(replace(cause, page=numbers[cause.page - 1]) if cause.page and images else cause
                            for cause in reading.causes))
        if not reading.pages:
            return None, causes if any(cause.by == PICTURES for cause in causes) else (*causes, *_undrawn(content, kind, problems))
        if reading.source == "text" and not reading.read:
            return None, causes
        drawn_left = _pages_left(content, numbers) if images else ()
        if text and not reading.read:  # not one page either: the header stands in the text, only the rows are looked for
            def rows() -> tuple[str, tuple[Cause, ...]]:
                texts, late = receipt_ocr.page_texts(images)
                left = _pages_left(content, [number for number, _ in texts]) if late else drawn_left
                return "\n".join(text for _, text in texts), (*_late(late), *left)

            if (spare := _spare_text(content, causes, rows)) is not None:
                return spare, causes
        pages = _with_ocr_inns(reading.pages, images) if reading.source == "pages" else reading.pages
        reading = replace(reading, pages=pages)
        texts, late = receipt_ocr.page_texts([images[number - 1] for number in reading.failed])
        fallback = [ScanReading(parse_upd_text(page_text), tuple(parse_upd_lines(page_text)), engine="tesseract")
                    for _, page_text in texts]
    causes += _late(late)
    seen = [number for number in numbers if number not in late]
    causes += _pages_left(content, seen) if late else drawn_left
    if not reading.read:
        merged = merge_readings(fallback, types)
        if merged.found.empty and not merged.lines:
            causes += (Cause("ocr_empty", TESSERACT),) if fallback else ()
        return replace(merged, warning=_warning(causes, bool(merged.lines) or not merged.found.empty), causes=causes), causes
    if reading.source == "text" and (length := len(closing.text_lines(text))) > closing.TEXT_LAYER_LIMIT:
        causes += (Cause(f"text_{closing.TEXT_LAYER_LIMIT}_of_{length}", TEXT),)
    engine = reading.model + (f", {TEXT_ENGINE}" if reading.source == "text" else "")
    view = model_view(reading.pages, types, engine)
    causes += view.causes
    if not reading.failed:
        return replace(view, warning=_warning(_left(causes), True), causes=causes), causes
    # The model's pages first (merged as one document), then what tesseract read of the others.
    merged = merge_readings([replace(view, pages=(), causes=()), *fallback], types)
    failed = [numbers[number - 1] for number in reading.failed]
    said = [template.format(pages=", ".join(map(str, pages)), why=why([cause for cause in causes if cause.page in pages and cause.by != TESSERACT]))
            for template, pages in ((PAGES_FAILED, [number for number in failed if number not in late]), (PAGES_LOST, late)) if pages]
    return replace(merged, warning=". ".join(filter(None, (*said, _warning(drawn_left, True)))), pages=view.pages, causes=causes), causes


def _with_ocr_inns(pages: tuple[dict | None, ...], images: Sequence[Path]) -> tuple[dict | None, ...]:
    """A page whose seller ИНН fails its check digits (the model read «5256004951» off «5256084961», 27.10)
    gets the valid ИНН tesseract reads on the same picture (`closing.TEXT_INNS`) — what the misread one is put right
    by when it is a slip of one of them. Only those pages are read again: tesseract takes seconds a page."""
    return tuple(
        doc_reader.with_text_inns(page, receipt_ocr.page_text(images[number - 1]))
        if number <= len(images) and doc_reader.misread_inn(page, ("sellerInn",)) else page
        for number, page in enumerate(pages, start=1)
    )


def read_scan(content: bytes, kind: str | None, config: receipt_llm.LlmConfig | None,
              types: Sequence[str] = ITEM_TYPES_CANON) -> ScanReading:
    """The reading of one file (PDF / JPG / PNG): the document reader with a key, else text layer → tesseract. Read from
    the PDF's text, it says on which pages that text has codes without a character."""
    reading = _read_scan(content, kind, config, types)
    return replace(reading, undecoded=undecoded_where(content)) if TEXT_ENGINE in reading.engine else reading


def _read_scan(content: bytes, kind: str | None, config: receipt_llm.LlmConfig | None, types: Sequence[str]) -> ScanReading:
    causes: tuple[Cause, ...] = ()
    if kind not in RECOGNISED_KINDS:
        causes = (Cause("unsupported_type", SERVER),)
        return ScanReading(RecognisedUpd(), note=NO_TEXT, warning=_warning(causes, False), causes=causes)
    with receipt_ocr.until(time.monotonic() + PROGRAMS_UNTIL):
        if config is not None and config.ready:
            reading, causes = _model_reading(content, kind, config, types)
            if reading is not None:
                return reading
        if kind == "application/pdf" and (reading := _spare_text(content, causes, lambda: _drawn_text(content, kind))) is not None:
            return reading
        return _tesseract_reading(content, kind, causes)


def _tesseract_reading(content: bytes, kind: str, causes: tuple[Cause, ...]) -> ScanReading:
    """Header and rows by the rules off tesseract's text; `causes` — why no model read the file."""
    with receipt_ocr.watch() as problems, receipt_ocr.pages_read() as pages:
        try:
            found, note, text = recognise_upd_text(content, kind)
        except (OSError, SyntaxError) as error:
            found, note, text = RecognisedUpd(), NO_TEXT, ""
            causes = causes or (Cause("picture_too_large" if isinstance(error, PictureTooLarge) else "picture_damaged", PICTURES),)
    lines = tuple(parse_upd_lines(text))
    known = bool(causes)
    causes += _unseen(content, pages) if lines or not found.empty else _late(pages.late)
    if found.empty and lines:
        note = NO_HEADER
    elif found.empty:
        heavy = (Cause("text_too_heavy", TEXT),) if note == TOO_HEAVY else ()
        told = (cause for cause in _told(problems) if cause.code != NO_TIME or not pages.late)
        causes = tuple(dict.fromkeys((*causes, *heavy, *told))) or (Cause("ocr_empty", TESSERACT),)
    # «Распознавание недоступно на сервере» and «Файл слишком тяжёлый» say it themselves.
    warning = "" if note in (OCR_MISSING, TOO_HEAVY) and not known else _warning(causes, bool(lines) or not found.empty)
    return ScanReading(found, lines, note, warning, "tesseract", checks=_checks(lines), missing=_missing(lines), causes=causes)


def _unseen(content: bytes, pages: receipt_ocr.PagesRead) -> tuple[Cause, ...]:
    """What of a file `ocr_text` left out: the pages it had no time for, then those that were not even drawn."""
    return (*_late(pages.late), *_pages_left(content, pages.read if pages.asked else range(1, PAGES + 1)))


def _drawn_text(content: bytes, kind: str | None) -> tuple[str, tuple[Cause, ...]]:
    """Tesseract's text of a PDF whose pages were not drawn yet, and what of it was left out."""
    with receipt_ocr.pages_read() as pages:
        try:
            text = receipt_ocr.ocr_text(content, kind)
        except (receipt_ocr.OcrUnavailable, OSError, SyntaxError):
            return "", ()
    return text, _unseen(content, pages)


def _line_key(line: UpdLine) -> tuple[str, str, str]:
    return line.number, line.supplier_code, line.name.casefold()


def merge_readings(readings: list[ScanReading], types: Sequence[str] = ITEM_TYPES_CANON) -> ScanReading:
    """Pages (sheets) in their order. Every sheet read by the model — their pages merged and checked as one document
    (`closing.merge_pages`: each header field from the first page that has it, the totals from the last, the rows one
    after another, a repeated row once). Otherwise as before: each header field from the first reading that has it,
    the lines one after another, a row repeated (the same № п/п, code and name — a sheet scanned twice) once; the
    model's pages kept when every sheet has them."""
    if not readings:
        return ScanReading(RecognisedUpd(), note=NO_TEXT)
    unique = lambda values: " · ".join(dict.fromkeys(value for value in values if value))  # noqa: E731
    warning, engine = unique(reading.warning for reading in readings), unique(reading.engine for reading in readings)
    undecoded = " и ".join(f"лист {number}, {reading.undecoded}" if len(readings) > 1 else reading.undecoded
                          for number, reading in enumerate(readings, start=1) if reading.undecoded)
    if all(reading.complete for reading in readings):
        pages = tuple(page for reading in readings for page in reading.pages)
        whole = model_view(pages, types, engine)
        left = tuple(replace(cause, page=number) for number, reading in enumerate(readings, start=1) for cause in _left(reading.causes))
        return replace(whole, warning=warning, undecoded=undecoded, causes=(*whole.causes, *left))
    empty = RecognisedUpd()
    found = RecognisedUpd(**{
        name: next((value for reading in readings if (value := getattr(reading.found, name))), getattr(empty, name))
        for name in _HEADER
    })
    lines, seen = [], set()
    for reading in readings:
        for line in reading.lines:
            if (key := _line_key(line)) not in seen:
                seen.add(key)
                lines.append(line)
    note = header_note(found, lines)
    if note == NO_TEXT and all(reading.note and reading.note != NO_TEXT for reading in readings):
        note = readings[0].note  # «Распознавание недоступно…» says more than «не распознан»
    pages = tuple(page for reading in readings for page in reading.pages) if all(r.pages for r in readings) else ()
    causes = tuple(replace(cause, page=number) for number, reading in enumerate(readings, start=1) if reading.failed
                   for cause in _unanswered(reading.causes))  # of a merge the page is the sheet
    return ScanReading(found, tuple(lines), note, warning, engine, pages, _checks(lines), _missing(lines), undecoded, causes)


# What is read of a sheet that is no УПД goes nowhere by itself: its header is left out, its rows wait for a word each.
STRANGER = ("Лист {sheet} — не УПД: шапка с него не взята{rows}. В склеенном файле он остался; он лишний — загрузите УПД "
            "без него")
STRANGER_ROWS = ", строк с него {count} — подтвердите количество каждой или уберите её"
STRANGER_CHECK = "лист {number} — не УПД"
NO_UPD_ON_SHEET = "Лист {sheet}: ни шапки, ни строк УПД не нашлось — проверьте, тот ли это лист"
NO_UPD_AT_ALL = "Ни один лист не похож на УПД — проверьте, те ли это файлы"
_NOTHING = ("nothing_found", "no_rows", "ocr_empty")  # read, and nothing of a УПД is there


def _kinds(reading: ScanReading) -> set[str]:
    return {str(page.get("docKind") or "").strip().upper() for page in reading.pages if isinstance(page, dict)}


def _emptied(reading: ScanReading) -> ScanReading:
    """A sheet that keeps its place (and number) in the document and gives it nothing."""
    drop = (*closing.HEADER_KEYS, *closing.TOTAL_KEYS, "crossCheckTotal", closing.TEXT_INNS, "lines")
    return replace(reading, found=RecognisedUpd(), lines=(), pages=tuple(
        page and {key: value for key, value in page.items() if key not in drop} for page in reading.pages))


def merge_sheets(readings: Sequence[ScanReading], names: Sequence[str], types: Sequence[str] = ITEM_TYPES_CANON) -> ScanReading:
    """`merge_readings` of the files a person chose as the sheets of one УПД, one of which may be another document (a bill,
    a letter — the model calls every page of it OTHER). The others are read as if it were not there: nothing of it goes
    into the document or its sums; its rows, when the model gave some, stand where the sheet does, with a doubtful
    quantity. A sheet with nothing of a УПД and no word of the model on what it is — a question. Said by the sheet's
    number and file name."""
    said = lambda number: f"{number} «{names[number - 1]}»" if names[number - 1] else str(number)  # noqa: E731
    strange = [number for number, reading in enumerate(readings, start=1) if _kinds(reading) == {"OTHER"}]
    if strange and len(strange) == len(readings):
        return replace(merge_readings(list(readings), types), strangers=NO_UPD_AT_ALL)
    own = [_emptied(reading) if number in strange else reading for number, reading in enumerate(readings, start=1)]
    merged = merge_readings(own, types)
    known = {_line_key(line) for reading in own for line in reading.lines}
    lines, remarks = list(merged.lines), []
    something = bool(merged.lines) or not merged.found.empty  # nothing on any sheet — the reading itself says why
    for number, reading in reversed(list(enumerate(readings, start=1))):  # from the last: the places before stay
        if number in strange:
            rows = [replace(line, check=STRANGER_CHECK.format(number=number)) for line in reading.lines if _line_key(line) not in known]
            before = len(merge_readings(own[:number - 1], types).lines) if number > 1 else 0
            lines[before:before] = rows
            remarks.append(STRANGER.format(sheet=said(number), rows=STRANGER_ROWS.format(count=len(rows)) if rows else ""))
        elif something and not reading.lines and reading.found.empty and not _kinds(reading) - {""} \
                and all(cause.code in _NOTHING for cause in reading.causes):
            remarks.append(NO_UPD_ON_SHEET.format(sheet=said(number)))
    return replace(merged, lines=tuple(lines), strangers=". ".join(reversed(remarks)))


# --- kept with the file ------------------------------------------------------------------------------------------

def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    return value


def reading_json(reading: ScanReading) -> str:
    return json.dumps({
        "found": {name: _plain(getattr(reading.found, name)) for name in _HEADER},
        "lines": [_line_json(line) for line in reading.lines],
        "note": reading.note, "warning": reading.warning, "engine": reading.engine,
        "pages": list(reading.pages), **({"checks": list(reading.checks)} if reading.checks else {}),
        **({"missing": reading.missing} if reading.missing else {}),
        **({"undecoded": reading.undecoded} if reading.undecoded else {}),
        **({"causes": [asdict(cause) for cause in reading.causes]} if reading.causes else {}),
        **({"strangers": reading.strangers} if reading.strangers else {}),
    }, ensure_ascii=False)


def _line_json(line: UpdLine) -> dict:
    values = {key: _plain(value) for key, value in asdict(line).items() if key not in ("check", "fits", "unpriced", "maker_printed")}
    marks = {key: True for key in ("unpriced", "maker_printed") if getattr(line, key)}
    return values | check_answer(line.check, line.fits) | marks


def _decimal(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _date(value) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _causes(value) -> tuple[Cause, ...]:
    """The kept causes; anything that is not one is left out — a reading is never lost for them."""
    return tuple(Cause(item["code"], str(item.get("by") or ""), item["page"] if isinstance(item.get("page"), int) else 0)
                 for item in (value if isinstance(value, list) else []) if isinstance(item, dict) and isinstance(item.get("code"), str))


def reading_from_json(text: str | None) -> ScanReading | None:
    """A kept reading; None — nothing kept or not readable (the file is read again). A reading kept before the
    document reader (26.10.2026) has no «pages», one kept before 26.12.2026 no «causes»: it loads with none."""
    if not text:
        return None
    try:
        data = json.loads(text)
        found = data["found"]
        header = RecognisedUpd(**{
            name: _date(found.get(name)) if name.endswith("_date") else str(found.get(name) or "") for name in _HEADER
        })
        lines = tuple(UpdLine(**{
            **line,
            **{name: _decimal(line.get(name)) for name in ("quantity", "invoice_quantity", "packs")},
            **({"fits": tuple(float(value) for value in line["fits"])} if line.get("fits") else {}),
        }) for line in data["lines"])
        pages = data.get("pages") if isinstance(data.get("pages"), list) else []
        checks = data.get("checks") if isinstance(data.get("checks"), list) else []
        return ScanReading(header, lines, str(data.get("note") or ""), str(data.get("warning") or ""),
                           str(data.get("engine") or ""),
                           tuple(page if isinstance(page, dict) else None for page in pages), tuple(map(str, checks)),
                           str(data.get("missing") or ""), str(data.get("undecoded") or ""), _causes(data.get("causes")),
                           str(data.get("strangers") or ""))
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
