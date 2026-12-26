"""Why a УПД scan was not read (26.12.2026): the cause of every failed attempt is kept with the reading as a code, said in
Russian and returned by the API. The service and the programs are made up."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
from io import BytesIO
from uuid import UUID

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select

from app.modules.warehouse import receipt_ocr, scan_reading, scan_recognition
from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
from app.modules.warehouse.receipt_scan import NO_TEXT, RecognisedUpd
from app.modules.warehouse.scan_reading import (
    NO_HEADER, SPARE, ScanReading, failure, merge_readings, model_view, read_scan, reading_from_json, reading_json, reason, why,
)
from app.shared.doc_reader import pages as doc_pages
from app.shared.doc_reader import reader, transport
from app.shared.doc_reader.transport import Cause, LlmConfig
from app.shared.pdf_text import PdfLimitExceeded
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401  (fixture)
from tests.pdf_samples import identity_pdf
from tests.warehouse.test_receipt_llm import (  # noqa: F401  (fixtures)
    CONFIG, ELECTRONIC, KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand,
)

ROW = "1 Хомут нейлоновый 2,5х100 796 шт 5,000 10,00"
HEADER = "Счет-фактура № 9 от 01.10.2026 (1)\nПродавец: ООО Бета"


def _answer(content) -> bytes:
    return json.dumps({"choices": [{"message": {"content": content}}]}).encode()


# What the service does → (the code kept, the words shown).
SERVICE = {
    "timeout": (TimeoutError("timed out"), "timeout", "время ответа вышло"),
    "no connection": (ConnectionRefusedError("refused"), "no_connection", "нет связи с сервисом распознавания"),
    "401": (401, "http_401", "ключ не принят, код 401"),
    "402": (402, "http_402", "закончились деньги на счёте, код 402"),
    "403": (403, "http_403", "доступ закрыт, код 403"),
    "404": (404, "http_404", "сервис отклонил запрос, код 404"),
    "429": (429, "http_429", "слишком много запросов, код 429"),
    "500": (500, "http_500", "сервис распознавания неисправен, код 500"),
    "503": (503, "http_503", "сервис распознавания неисправен, код 503"),
    "not JSON": (_answer("извините, не могу"), "not_json", "ответ не по форме"),
    "empty": (_answer(""), "empty_answer", "пустой ответ"),
    "no text in the answer": (b'{"choices": []}', "empty_answer", "пустой ответ"),
    "a page of the relay": (b"<html>bad gateway</html>", "bad_answer", "ответ сервиса не читается"),
}


def _service(monkeypatch, main, fallback=None):
    """`urlopen` that answers each model in its own way."""
    def urlopen(request, timeout):
        body = json.loads(request.data.decode())
        step = main if body["model"] == CONFIG.model else fallback
        if isinstance(step, Exception):
            raise step
        if isinstance(step, int):
            raise urllib.error.HTTPError(request.full_url, step, "error", {}, io.BytesIO(f"Bearer {KEY} at {request.full_url}".encode()))
        return io.BytesIO(step)

    monkeypatch.setattr(transport.urllib.request, "urlopen", urlopen)


@pytest.fixture()
def upright(monkeypatch):
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)

    def draw(content, folder):
        page = folder / "page-1.png"
        page.write_bytes(_png())
        return [page]

    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)


def _codes(reading) -> list[tuple[str, str, int]]:
    return [(cause.code, cause.by, cause.page) for cause in reading.causes]


@pytest.mark.parametrize("spare", ["tesseract reads it", "tesseract reads nothing"])
@pytest.mark.parametrize("document", ["scan", "electronic"])
@pytest.mark.parametrize("fallback", ["the same", "500", "timeout"])
@pytest.mark.parametrize("main", SERVICE)
def test_every_failure_of_the_service_is_kept_as_its_code_and_said(monkeypatch, upright, main, fallback, document, spare):
    step, code, words = SERVICE[main]
    second = SERVICE[main if fallback == "the same" else fallback]
    _service(monkeypatch, step, second[0])
    reads = spare == "tesseract reads it"
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: f"{HEADER}\n{ROW}" if reads else "")
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: ROW if reads else "")
    content, kind = (_png(), "image/png") if document == "scan" else (identity_pdf(ELECTRONIC), "application/pdf")
    reading = read_scan(content, kind, CONFIG)

    models = [(kept, by, page) for kept, by, page in _codes(reading) if by in ("main", "fallback")]
    where = 0 if document == "electronic" else 1  # the text of the whole document, or its page
    assert set(models) == {(code, "main", where), (second[1], "fallback", where)}
    rest = [(kept, by) for kept, by, _ in _codes(reading) if by not in ("main", "fallback")]
    assert rest == ([] if reads else [("no_rows", "text")] if document == "electronic" else [("ocr_empty", "tesseract")])

    said = words if words == second[2] else f"основная — {words}; запасная — {second[2]}"
    answered = {code, second[1]} <= {"not_json", "empty_answer"}
    lead = "Ответ модели распознавания не прочитан" if answered else "Модель распознавания не ответила"
    assert reading.warning == f"{lead}: {said}" + (SPARE if reads else "")
    told = failure(reading)
    assert set(told) == {"reason", "causes"} and told["reason"] == said
    assert [(item["code"], item["by"], item["page"]) for item in told["causes"]] == _codes(reading)
    assert all(item["reason"] == reason(cause) and item["reason"] for item, cause in zip(told["causes"], reading.causes))
    kept = reading_json(reading)
    assert reading_from_json(kept) == reading
    assert KEY not in kept and "http://" not in kept and "https://" not in kept and "Bearer" not in kept
    assert bool(reading.lines) == reads and reading.failed


def _missing(name):
    return None


def _run(outcome):
    def run(arguments, **options):
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(arguments, outcome, b"", b"secret /srv/path")
    return run


def _picture_pdf() -> bytes:
    out = BytesIO()
    Image.new("L", (30, 20), 255).save(out, "PDF")
    return out.getvalue()


def _locked_pdf() -> bytes:
    writer = PdfWriter()
    writer.append(PdfReader(BytesIO(_picture_pdf())))
    writer.encrypt("пароль")
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


SCAN_PDF = _picture_pdf()
SIXTY = subprocess.TimeoutExpired("pdftoppm", 60)


@pytest.mark.parametrize("model", ["with a model", "without a key"])
@pytest.mark.parametrize(("content", "kind", "which", "run", "code", "by", "words"), [
    (SCAN_PDF, "application/pdf", _missing, 0, "program_missing", "pictures", "На сервере нет программы чтения"),
    (SCAN_PDF, "application/pdf", None, 1, "program_failed", "pictures", "Программа чтения не справилась с файлом"),
    (SCAN_PDF, "application/pdf", None, SIXTY, "program_timeout", "pictures", "Программа чтения не уложилась в 60 с"),
    (SCAN_PDF, "application/pdf", None, 0, "no_pages", "pictures", "Страницы файла не удалось показать картинкой"),
    (b"%PDF-1.4 broken", "application/pdf", None, 1, "file_damaged", "pictures", "Файл PDF повреждён"),
    (_locked_pdf(), "application/pdf", None, 1, "file_locked", "pictures", "PDF закрыт паролем"),
    (b"\x89PNG broken", "image/png", None, 0, "picture_damaged", "pictures", "Картинка не открывается"),
    (b"PK", "application/zip", None, 0, "unsupported_type", "server", "Файл не PDF, JPG или PNG"),
    (b"", None, None, 0, "unsupported_type", "server", "Файл не PDF, JPG или PNG"),
], ids=["missing", "failed", "over 60 s", "drew nothing", "damaged", "locked", "broken picture", "zip", "unknown"])
def test_a_file_no_model_could_be_shown_never_says_the_model_did_not_answer(monkeypatch, model, content, kind, which, run, code, by, words):
    monkeypatch.setattr(doc_pages.shutil, "which", which or (lambda name: f"/usr/bin/{name}"))
    monkeypatch.setattr(doc_pages.subprocess, "run", _run(run))
    _service(monkeypatch, AssertionError("no model is asked"))
    asked = model == "with a model"
    reading = read_scan(content, kind, CONFIG if asked else LlmConfig())
    assert reading.lines == () and reading.found.empty and reading.failed
    assert "не ответила" not in reading.warning
    if asked or by == "server":
        assert _codes(reading)[0] == (code, by, 0) and reading.warning == words, _codes(reading)
    else:  # tesseract alone met the file: it is told by what its programs did
        assert reading.causes and reading.causes[0].by in ("pictures", "tesseract")
    assert "secret" not in reading_json(reading) and "/srv" not in reading_json(reading)


def test_a_picture_over_the_limit_and_a_program_over_its_time_are_told(monkeypatch):
    monkeypatch.setattr(doc_pages.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(doc_pages, "check_picture", lambda content: (_ for _ in ()).throw(doc_pages.PictureTooLarge("Картинка 9×9")))
    for config in (CONFIG, LlmConfig()):
        reading = read_scan(_png(), "image/png", config)
        assert _codes(reading)[0] == ("picture_too_large", "pictures", 0) and reading.warning == "Картинка слишком большая"
    monkeypatch.undo()
    monkeypatch.setattr(doc_pages.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(doc_pages.subprocess, "run", _run(subprocess.TimeoutExpired("tesseract", 60)))
    reading = read_scan(_png(), "image/png", LlmConfig())
    assert ("program_timeout", "tesseract", 0) in _codes(reading) and reading.warning == "Программа чтения не уложилась в 60 с"


@pytest.mark.parametrize(("error", "code"), [(PdfLimitExceeded("x"), "text_too_heavy"), (RuntimeError("x"), "text_damaged")])
def test_a_text_layer_that_could_not_be_read_is_told_when_the_pages_were_not_read_either(monkeypatch, upright, error, code):
    def broken(content):
        raise error

    monkeypatch.setattr(reader, "pdf_text", broken)
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "")
    _service(monkeypatch, 500, 500)
    reading = read_scan(SCAN_PDF, "application/pdf", CONFIG)
    assert _codes(reading)[0] == (code, "text", 0) and ("http_500", "main", 1) in _codes(reading)
    _service(monkeypatch, _reply(PAGE_1))  # the pages were read: nothing failed, the storekeeper is told nothing
    whole = read_scan(SCAN_PDF, "application/pdf", CONFIG)
    assert not whole.failed and failure(whole) is None and whole.warning == ""


# --- a good reading, old readings, headers ------------------------------------------------------------------------------

def test_a_good_reading_is_stored_as_before_and_an_old_one_loads(monkeypatch, upright):
    _service(monkeypatch, _reply(PAGE_1))
    for content, kind in ((_png(), "image/png"), (identity_pdf(ELECTRONIC), "application/pdf")):
        kept = json.loads(reading_json(read_scan(content, kind, CONFIG)))
        assert list(kept) == ["found", "lines", "note", "warning", "engine", "pages"] and kept["warning"] == ""
        assert failure(reading_from_json(json.dumps(kept))) is None
    _service(monkeypatch, 500, _reply(PAGE_1))  # the fallback model read it: whole, no cause
    assert "causes" not in json.loads(reading_json(read_scan(_png(), "image/png", CONFIG)))
    old = {"found": {"supplier": "ООО Бета"}, "lines": [], "note": "", "warning": "Модель распознавания не ответила — …", "engine": "tesseract"}
    assert reading_from_json(json.dumps(old)).causes == () and reading_from_json(json.dumps(old)).warning == old["warning"]
    for odd in ("x", [1, None, {}, {"code": 5}], {"code": "timeout"}, None):
        assert reading_from_json(json.dumps({**old, "causes": odd})).causes == ()
    newer = {**old, "causes": [{"code": "of tomorrow", "by": "x", "page": 1, "more": 1}], "reread": "x"}
    assert reading_from_json(json.dumps(newer)).causes == (Cause("of tomorrow", "x", 1),) and reason(Cause("of tomorrow"))


def test_rows_without_a_header_are_kept_and_the_note_names_the_header(monkeypatch, upright):
    sheet = {"docKind": "UPD", "lines": PAGE_2["lines"]}
    assert model_view((sheet,)).note == NO_HEADER and len(model_view((sheet,)).lines) == 1 and not model_view((sheet,)).failed
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: ROW)
    spare = read_scan(_png(), "image/png", LlmConfig())
    assert (spare.note, len(spare.lines), spare.warning, spare.causes) == (NO_HEADER, 1, "", ())
    sources = scan_recognition.ScanSources()
    for note in (NO_HEADER, NO_TEXT):  # as kept now and before
        answer = scan_recognition.scan_answer(sources, "/f/1", ScanReading(RecognisedUpd(), spare.lines, note))
        assert answer["note"].startswith("Шапка не распознана — заполните вручную. Строки прочитаны со скана (1)") and "failure" not in answer
    empty = model_view(({"docKind": "OTHER", "lines": []},), engine="m")
    assert (empty.note, _codes(empty), empty.failed) == (NO_TEXT, [("nothing_found", "main", 0)], True)


def test_an_electronic_pdf_with_a_header_and_no_rows_gets_them_from_tesseract(monkeypatch, upright):
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: ROW)
    _service(monkeypatch, 500, 500)
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    assert (reading.found.upd_number, reading.engine, len(reading.lines)) == ("А-17", "текст PDF · tesseract", 1)
    assert reading.warning.endswith(SPARE) and reading.failed
    without_key = read_scan(identity_pdf(ELECTRONIC), "application/pdf", LlmConfig())
    assert (without_key.found.upd_number, len(without_key.lines), without_key.warning, without_key.failed) == ("А-17", 1, "", False)


def test_after_a_long_model_stage_the_header_comes_at_once_without_tesseract(monkeypatch, upright):
    """The screen waits four minutes: rows that come later than that are no help, the header still is."""
    now = [0.0]
    monkeypatch.setattr(scan_reading, "time", type("Time", (), {"monotonic": staticmethod(lambda: now[0])}))
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: ROW)

    def late(config, model, messages, options, timeout):
        now[0] += took
        raise transport.LlmError("нет ответа: timed out", code="timeout")

    monkeypatch.setattr(transport, "complete", late)
    for took, rows, rest in ((59, 1, []), (60, 0, [("no_rows", "text", 0), ("no_time", "tesseract", 0)])):
        now[0] = 0.0
        reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
        assert (reading.found.upd_number, len(reading.lines)) == ("А-17", rows) and _codes(reading)[2:] == rest


def test_a_merge_names_the_sheet_and_a_whole_one_has_no_cause(monkeypatch, upright):
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "")
    _service(monkeypatch, _reply(PAGE_1))
    good = read_scan(_png(), "image/png", CONFIG)
    _service(monkeypatch, 429, 401)
    bad = read_scan(_png(), "image/png", CONFIG)
    merged = merge_readings([good, bad])
    assert merged.lines == good.lines and merged.failed and {cause.page for cause in merged.causes} == {2}
    assert merged.warning == bad.warning == "Модель распознавания не ответила: основная — слишком много запросов, код 429; запасная — ключ не принят, код 401"
    blank = model_view(({"docKind": "UPD", "lines": []},), engine="m")
    assert blank.failed and not merge_readings([good, blank]).failed  # an empty last sheet of a read document


# --- more pages than are drawn ------------------------------------------------------------------------------------------

def _pages_pdf(count: int) -> bytes:
    out, page = BytesIO(), Image.new("L", (30, 20), 255)
    page.save(out, "PDF", save_all=True, append_images=[page] * (count - 1))
    return out.getvalue()


REST = "Прочитаны первые 10 страниц из 12 — остальные сверьте с документом"
LEFT = ("first_10_of_12", "pictures", 0)


@pytest.mark.parametrize("pages", [1, 9, 10, 11, 12, 23])
def test_a_file_with_more_pages_than_are_drawn_is_never_whole(monkeypatch, pages):
    def draw(content, folder):
        found = [folder / f"page-{number:02d}.png" for number in range(1, min(pages, doc_pages.PAGES) + 1)]
        for page in found:
            page.write_bytes(_png())
        return found

    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    _service(monkeypatch, _reply(PAGE_1))
    reading = read_scan(_pages_pdf(pages), "application/pdf", CONFIG)
    assert reading.complete and len(reading.pages) == min(pages, 10) and reading.lines
    told = failure(reading)
    if pages <= 10:
        assert (reading.causes, reading.warning, told) == ((), "", None) and "causes" not in json.loads(reading_json(reading))
        return
    said = f"рочитаны первые 10 страниц из {pages}"
    assert _codes(reading) == [(f"first_10_of_{pages}", "pictures", 0)] and reading.failed
    assert reading.warning == f"П{said} — остальные сверьте с документом" and told["reason"] == f"п{said}"
    assert reading_from_json(reading_json(reading)) == reading
    note = scan_recognition.scan_answer(scan_recognition.ScanSources(), "/f/1", reading)["note"]
    assert note.endswith(f"П{said} — остальные сверьте с документом")


def test_the_pages_left_out_are_said_beside_what_else_failed_and_after_a_merge(monkeypatch):
    def draw(content, folder):
        found = [folder / f"page-{number:02d}.png" for number in range(1, 11)]
        for page in found:
            page.write_bytes(_png())
        return found

    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: f"{HEADER}\n{ROW}")
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: f"{HEADER}\n{ROW}")
    long = _pages_pdf(12)
    _service(monkeypatch, _reply(PAGE_1))
    whole = read_scan(long, "application/pdf", CONFIG)
    _service(monkeypatch, 429, 429)
    spare = read_scan(long, "application/pdf", CONFIG)
    assert LEFT in _codes(spare) and spare.warning == f"Модель распознавания не ответила: слишком много запросов, код 429{SPARE}. {REST}"
    assert failure(spare)["reason"] == "слишком много запросов, код 429; прочитаны первые 10 страниц из 12"
    by_rules = read_scan(long, "application/pdf", LlmConfig())
    assert (_codes(by_rules), by_rules.warning) == ([LEFT], REST)
    _service(monkeypatch, _reply(PAGE_2))
    sheet = read_scan(_png(), "image/png", CONFIG)
    merged = merge_readings([sheet, whole])
    assert merged.complete and merged.failed and _codes(merged) == [("first_10_of_12", "pictures", 2)] and merged.warning == REST


# --- the answer ---------------------------------------------------------------------------------------------------------

def _uploaded(admin) -> dict:
    job = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
    return admin.get(f"/api/stock/receipts/scan-jobs/{job['id']}").json()


def test_the_api_says_why_and_a_whole_reading_says_nothing(stand, api):  # noqa: F811
    admin, sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    api(500, 500, 500, _reply(PAGE_1))
    failed = _uploaded(admin)
    assert failed["result"]["failure"]["reason"] == "сервис распознавания неисправен, код 500"
    assert failed["result"]["note"] == f"{NO_TEXT}. Модель распознавания не ответила: сервис распознавания неисправен, код 500"
    with sessions() as session:
        kept = json.loads(session.scalar(select(WarehouseReceiptFileRow.recognition).where(
            WarehouseReceiptFileRow.id == UUID(failed["scan_file"].rsplit("/", 1)[1]))))
    assert [cause["code"] for cause in kept["causes"]] == ["http_500", "http_500", "http_500", "ocr_empty"]
    assert "failure" not in _uploaded(admin)["result"]


def test_a_crash_says_so(stand, monkeypatch):  # noqa: F811
    admin, _sessions = stand

    def broken(*args):
        raise RuntimeError(f"boom {KEY}")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    done = _uploaded(admin)
    assert done["result"]["note"] == scan_recognition.FAILED and KEY not in json.dumps(done)
    assert done["result"]["failure"] == {"reason": "ошибка сервера при чтении", "causes": [
        {"code": "crashed", "by": "server", "page": 0, "reason": "ошибка сервера при чтении"}]}


def test_two_timeouts_of_the_main_model_leave_the_fallback_unasked_and_say_so(monkeypatch):
    """The time rule itself is not changed here: what happened is told."""
    now = [0.0]

    def late(config, model, messages, options, timeout):
        now[0] += timeout
        raise transport.LlmError("нет ответа: timed out", retry=True, code="timeout")

    monkeypatch.setattr(transport, "complete", late)
    reading = reader.read_closing(CONFIG, text="", pictures=lambda: [b"1"], clock=lambda: now[0], budget=200)
    assert [(cause.code, cause.by, cause.page) for cause in reading.causes] == [("timeout", "main", 1), ("timeout", "main", 1), ("no_time", "fallback", 1)]
    assert why(reading.causes) == "основная — время ответа вышло; запасная — время на документ вышло"
