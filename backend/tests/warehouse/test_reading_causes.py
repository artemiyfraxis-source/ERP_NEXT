"""Why a УПД scan was not read (26.12.2026): the cause of every failed attempt is kept with the reading as a code, said in
Russian and returned by the API. The service and the programs are made up."""

from __future__ import annotations

import io
import json
import subprocess
import urllib.error
from concurrent.futures import ThreadPoolExecutor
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
from app.shared.doc_reader import closing, reader, transport
from app.shared.doc_reader.transport import Calls, Cause, LlmConfig, LlmError, Plan
from app.shared.pdf_text import PdfLimitExceeded
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401  (fixture)
from tests.pdf_samples import identity_pdf
from tests.warehouse.test_receipt_llm import (  # noqa: F401  (fixtures)
    CONFIG, ELECTRONIC, KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand,
)

REAL_PAGE_TEXT = receipt_ocr.page_text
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
    # The text of the whole document, and — late, broken or out of form, never refused — its page; a scan has the page only.
    tired = {"timeout", "not_json", "empty_answer", "bad_answer", "http_500", "http_503"}
    asked = {1} if document == "scan" else {0, 1} if {code, second[1]} <= tired else {0}
    expected = {(kept, by, page) for page in asked for kept, by in ((code, "main"), (second[1], "fallback"))}
    if document == "electronic" and code == "timeout":
        expected -= {(code, "main", 1)}  # it had its full time in this document
    assert set(models) == expected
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
    _service(monkeypatch, 500, _reply(PAGE_1))  # the fallback model read it: whole, and only that is added
    spare = json.loads(reading_json(read_scan(_png(), "image/png", CONFIG)))
    assert [cause["code"] for cause in spare.pop("causes")] == ["http_500", "http_500", "read"]
    assert list(spare) == list(kept) and failure(reading_from_json(json.dumps(spare))) is None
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
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: ROW)
    _service(monkeypatch, 500, 500)
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    assert (reading.found.upd_number, reading.engine, len(reading.lines)) == ("А-17", "текст PDF · tesseract", 1)
    assert reading.warning.endswith(SPARE) and reading.failed
    without_key = read_scan(identity_pdf(ELECTRONIC), "application/pdf", LlmConfig())
    assert (without_key.found.upd_number, len(without_key.lines), without_key.warning, without_key.failed) == ("А-17", 1, "", False)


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


REST = "Прочитаны первые 10 страниц из 12 — остальное сверьте с документом"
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
    assert reading.warning == f"П{said} — остальное сверьте с документом" and told["reason"] == f"п{said}"
    assert reading_from_json(reading_json(reading)) == reading
    note = scan_recognition.scan_answer(scan_recognition.ScanSources(), "/f/1", reading)["note"]
    assert note.endswith(f"П{said} — остальное сверьте с документом")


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


# --- time and calls of one document -------------------------------------------------------------------------------------

class World:
    """Made-up time. A model's call takes `seconds[(model, what)]` (a string — that answer at once), cut by its timeout; the
    pages are read by PARALLEL workers, each with a time of its own; drawing, turning and tesseract take seconds too."""

    def __init__(self, monkeypatch, pages: int, drawing=1.0, turning=2.0, ocr=8.0, text="", **seconds):
        self.now, self.log, self.seconds, self.posts = 0.0, [], seconds, 0
        clock = type("Time", (), {"monotonic": staticmethod(lambda: self.now)})
        monkeypatch.setattr(scan_reading, "time", clock)
        monkeypatch.setattr(doc_pages, "time", clock)
        monkeypatch.setattr(transport, "_post", self.post)
        monkeypatch.setattr(reader, "ThreadPoolExecutor", lambda max_workers, **more: Workers(self, max_workers))
        monkeypatch.setattr(reader, "Calls", type("TimedCalls", (Calls,), {"main_late": MomentKnown(self)}))
        monkeypatch.setattr(reader, "text_layer_or_why", lambda content: (text, ""))
        self.file = _pages_pdf(pages)

        def draw(content, kind, folder):
            found = [folder / f"page-{number:02d}.png" for number in range(1, min(pages, doc_pages.PAGES) + 1)]
            for page in found:
                self.now += drawing
                page.write_bytes(_png())
            return found

        def program(seconds, done, late):
            left = receipt_ocr.time_left()
            self.now += max(0.0, min(seconds, left))
            if seconds > left and isinstance(late, Exception):
                raise late
            return done if seconds <= left else late

        monkeypatch.setattr(doc_pages.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(receipt_ocr, "page_images", draw)
        monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: program(turning, 0, doc_pages.TurnUnknown("p")))
        monkeypatch.setattr(receipt_ocr, "page_text", lambda image: program(ocr, ROW, ""))

    def post(self, config, payload, timeout):
        self.posts += 1
        by = "main" if payload["model"] == config.model else "fallback"
        what = "text" if isinstance(payload["messages"][0]["content"], str) else "page"
        takes = self.seconds.get(f"{by}_{what}", 8)
        self.log.append((by, what, round(self.now), round(timeout)))
        if isinstance(takes, int) and takes >= 400:
            self.now += 1
            raise LlmError(f"HTTP {takes}", status=takes, retry=takes >= 500 or takes == 429)
        self.now += min(takes, timeout)
        if takes >= timeout:
            raise LlmError("нет ответа: timed out", retry=True, code="timeout")
        return {"choices": [{"message": {"content": json.dumps(PAGE_1)}}]}

    def read(self):
        return read_scan(self.file, "application/pdf", CONFIG)


class MomentKnown:
    """`Calls.main_late` in the made-up time: the workers are run one after another, so what one of them learnt at the 150th
    second is not known to another that starts at the 30th."""

    def __init__(self, world):
        self.world = world

    def __get__(self, calls, owner=None):
        return self.world.now >= calls.__dict__.get("late_at", float("inf"))

    def __set__(self, calls, late):
        if late:
            calls.__dict__["late_at"] = min(self.world.now, calls.__dict__.get("late_at", float("inf")))


class Workers:
    def __init__(self, world, count):
        self.world, self.free = world, [world.now] * count

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return False

    def map(self, function, items):
        out = []
        for item in items:
            first = self.free.index(min(self.free))
            self.world.now = self.free[first]
            out.append(function(item))
            self.free[first] = self.world.now
        self.world.now = max(self.free)
        return out


LATE = 399  # longer than any timeout, no HTTP status
WAVES = {"fast": 8, "slow": 40, "timed out": LATE}


@pytest.mark.parametrize("second", WAVES)
@pytest.mark.parametrize("first", WAVES)
@pytest.mark.parametrize("pages", [1, 5, 7, 10, 14])
@pytest.mark.parametrize("document", ["electronic", "scan"])
def test_whatever_is_slow_the_answer_comes_before_the_screen_gives_up(monkeypatch, document, pages, first, second):
    """`first` — the main model, `second` — the fallback one, both of the text and of its pages."""
    world = World(monkeypatch, pages, text="текст" if document == "electronic" else "", main_text=WAVES[first], main_page=WAVES[first],
                  fallback_text=WAVES[second], fallback_page=WAVES[second])
    reading = world.read()
    assert world.now <= scan_reading.PROGRAMS_UNTIL < 240 and world.posts <= scan_reading.PLAN.calls
    assert all(start + timeout <= scan_reading.PLAN.total + 0.5 for _, _, start, timeout in world.log), "no call outlives the models' time"
    drawn, seen = min(pages, 10), len([page for page in reading.pages if page])
    assert world.log[0] == (("main", "text", 0, 120) if document == "electronic" else ("main", "page", 3 * drawn, 120)), "as long as before"
    for by, what, start, timeout in world.log:
        if by == "main":
            assert timeout == min(120, 200 - start), "the first call of the main model has its own time on every page"
    if document == "electronic" and (first != "timed out" or second != "timed out"):
        assert reading.complete and not reading.failed and world.posts == (1 if first != "timed out" else 2)
    if document == "scan" and first == "timed out" and second != "timed out":
        assert [start for by, _, start, _ in world.log if by == "main"] == [3 * drawn] * min(drawn, reader.PARALLEL), "asked by the first pages only"
        assert seen == drawn if second == "fast" else seen >= min(drawn, 4)
    if document == "scan" and first != "timed out":
        assert seen == drawn and world.posts == drawn, "every page, as before"
    if first == "timed out" and second == "timed out":
        assert seen == 0 and reading.failed and {"main", "fallback"} == {by for by, *_ in world.log}
        assert ("timeout", "main") in {(cause.code, cause.by) for cause in reading.causes}
    if document == "scan" and pages > 10 and reading.lines:
        assert any(cause.code.endswith("_of_14") for cause in reading.causes) and reading.failed


def test_a_good_answer_that_takes_two_minutes_is_not_lost(monkeypatch):
    for took in (72, 90, 119):
        world = World(monkeypatch, 7, text="текст", main_text=took)
        assert world.read().engine.endswith("текст PDF") and world.posts == 1 and world.now == took
        world = World(monkeypatch, 1, main_page=took)
        assert world.read().complete and world.posts == 1


def test_after_its_timeout_the_main_model_is_not_asked_again_in_the_document(monkeypatch):
    world = World(monkeypatch, 10, main_page=LATE)
    reading = world.read()
    assert reading.complete and not reading.failed and reading.engine == CONFIG.fallback_model
    assert world.posts == 4 + 10 and [by for by, *_ in world.log].count("main") == 4
    assert world.read().complete and world.log[world.posts // 2][0] == "main", "the next document asks it again"
    # A quick failure is no timeout: every page asks it.
    world = World(monkeypatch, 6, main_page=503)
    assert world.read().complete and [by for by, *_ in world.log].count("main") == 12
    # No fallback model — nobody else to ask.
    world = World(monkeypatch, 6, main_page=LATE)
    alone = LlmConfig(base_url=CONFIG.base_url, api_key=KEY, fallback_model="")
    assert not read_scan(world.file, "application/pdf", alone).complete and {by for by, *_ in world.log} == {"main"} and world.posts == 6


def test_ten_pages_of_fifty_seconds_are_all_read(monkeypatch):
    world = World(monkeypatch, 10, drawing=0.5, turning=0.0, main_page=50)
    reading = world.read()
    assert reading.complete and not reading.failed and world.posts == 10
    assert [round(start) for _, _, start, _ in world.log] == [5] * 4 + [55] * 4 + [105] * 2 and world.now == 155


def test_the_seconds_of_each_model_written_out(monkeypatch):
    # A one-page scan: 3 s to draw it, 120 for the main model, the rest until the 200th second the fallback one's.
    world = World(monkeypatch, 1, main_page=LATE, fallback_page=LATE)
    world.read()
    assert world.log == [("main", "page", 3, 120), ("fallback", "page", 123, 77)] and world.now == 208, "then tesseract, 8 s"
    # Ten pages take 30 s to draw: 50 s are left for the fallback model.
    world = World(monkeypatch, 10, main_page=LATE, fallback_page=8)
    world.read()
    assert world.log[0] == ("main", "page", 30, 120) and ("fallback", "page", 150, 50) in world.log
    # The pages that start after its timeout are not waited for twice.
    assert [(by, start) for by, _, start, _ in world.log] == [("main", 30), ("fallback", 150)] * 4 + [("fallback", 158)] * 4 + [("fallback", 166)] * 2
    assert world.now == 174
    # An electronic PDF: 120 s and 80 s for the text; both late — no time for its pages, tesseract looks for the rows.
    world = World(monkeypatch, 7, text="текст", main_text=LATE, fallback_text=LATE)
    reading = world.read()
    assert world.log == [("main", "text", 0, 120), ("fallback", "text", 120, 80)] and world.now == 220 and reading.failed
    # Both failed at once: the pages, each with the main model's own time.
    world = World(monkeypatch, 7, text="текст", main_text=503, fallback_text=503, main_page=50)
    reading = world.read()
    assert world.log[:3] == [("main", "text", 0, 120), ("main", "text", 1, 120), ("fallback", "text", 2, 120)]
    assert world.log[3:] == [("main", "page", 10, 120)] * 4 + [("main", "page", 60, 120)] * 3 and world.now == 110
    assert reading.complete and not reading.failed and reading.warning == "" and reading.engine == CONFIG.model
    world = World(monkeypatch, 1, main_page=503)
    assert world.read().complete and [by for by, *_ in world.log] == ["main", "main", "fallback"]


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 429])
def test_a_refusal_is_not_answered_with_more_calls(monkeypatch, status):
    for main, fallback in ((status, status), (status, LATE), (LATE, status), (503, status)):
        world = World(monkeypatch, 7, text="текст", main_text=main, fallback_text=fallback)
        world.read()
        assert {what for _, what, *_ in world.log} == {"text"} and world.posts <= 3
    world = World(monkeypatch, 7, text="текст", main_text=503, fallback_text=503)
    assert world.read().complete and {what for _, what, *_ in world.log} == {"text", "page"}


def test_a_document_has_a_limit_of_calls(monkeypatch):
    world = World(monkeypatch, 10, main_page=503, fallback_page=503, ocr=1.0)
    reading = world.read()
    assert world.posts == 30 and reading.failed  # ten pages, three calls each
    world = World(monkeypatch, 10, text="текст", main_text=503, fallback_text=503, main_page=503, fallback_page=503, ocr=1.0)
    reading = world.read()
    assert world.posts == 30 and ("no_calls", "main", 10) in _codes(reading)
    assert "код 503" in reading.warning and "запросы на документ кончились" not in why([cause for cause in reading.causes if cause.page == 9])
    gappy = {**PAGE_1, "lines": [{**PAGE_1["lines"][0], "seq": 1}, {**PAGE_1["lines"][1], "seq": 3}]}
    world = World(monkeypatch, 10)
    monkeypatch.setattr(transport, "message_text", lambda answer: json.dumps(gappy))
    assert world.read().complete and world.posts == 20, "each page once more for the gap in its numbers"
    calls = Calls(2)
    assert [calls.take() for _ in range(4)] == [True, True, False, False]


def _fussy(world, refused):
    """The service that names one parameter it does not take at a time."""
    real = world.post

    def post(config, payload, timeout):
        named = next((name for name in refused if name in payload), None)
        if named is None:
            return real(config, payload, timeout)
        world.posts += 1
        world.now += 0.1
        raise LlmError(f"HTTP 400: {named} is not supported", status=400)

    return post


def test_refused_parameters_are_found_out_once_and_ten_healthy_pages_are_read(monkeypatch):
    refused = ("response_format", "temperature", "reasoning_effort")
    world = World(monkeypatch, 10)
    monkeypatch.setattr(transport, "_post", _fussy(world, refused))
    assert world.read().complete and world.posts == 10 + 3
    # Really at once: at the worst each of the four workers finds each parameter out for itself.
    monkeypatch.undo()
    world = World(monkeypatch, 10)
    monkeypatch.setattr(reader, "ThreadPoolExecutor", ThreadPoolExecutor)
    monkeypatch.setattr(transport, "_post", _fussy(world, refused))
    assert world.read().complete and world.posts <= 10 + 3 * reader.PARALLEL < scan_reading.PLAN.calls


def test_what_one_model_refuses_the_other_is_still_given(monkeypatch):
    """The main model is down for page 1 and the fallback one takes no `temperature`: the main one gets it on every page."""
    world = World(monkeypatch, 6)
    real, sent = world.post, []

    def post(config, payload, timeout):
        by = "main" if payload["model"] == config.model else "fallback"
        sent.append((by, "temperature" in payload))
        if by == "main" and len(sent) <= 2:
            raise LlmError("HTTP 503", status=503, retry=True)
        if by == "fallback" and "temperature" in payload:
            raise LlmError("HTTP 400: temperature is not supported", status=400)
        return real(config, payload, timeout)

    monkeypatch.setattr(transport, "_post", post)
    assert world.read().complete
    assert sent == [("main", True)] * 2 + [("fallback", True), ("fallback", False)] + [("main", True)] * 5


def test_which_page_the_fallback_model_read_is_kept_and_is_no_failure(monkeypatch, upright):
    world = World(monkeypatch, 6, main_page=LATE)
    reading = world.read()
    assert reading.complete and not reading.failed and failure(reading) is None and reading.warning == ""
    assert _codes(reading) == [cause for page in (1, 2, 3, 4) for cause in (("timeout", "main", page), ("read", "fallback", page))] + [
        ("read", "fallback", 5), ("read", "fallback", 6)], "5 and 6 went to it at once"
    assert reading_from_json(reading_json(reading)).causes == reading.causes
    assert _codes(World(monkeypatch, 6).read()) == [], "all by the main model: as before"
    # One more page nobody read: only its causes are said, alone and in a merge.
    broken = scan_reading.replace(reading, pages=(*reading.pages, None), causes=(*reading.causes, Cause("timeout", "main", 7), Cause("http_500", "fallback", 7)))
    assert [(cause["code"], cause["page"]) for cause in failure(broken)["causes"]] == [("timeout", 7), ("http_500", 7)]
    assert why(broken.causes) == "основная — время ответа вышло; запасная — сервис распознавания неисправен, код 500"
    assert _codes(merge_readings([reading, broken])) == [("timeout", "main", 2), ("http_500", "fallback", 2)]
    # The pages beyond the tenth are all that is wrong with it.
    left = scan_reading.replace(reading, causes=(*reading.causes, Cause("first_6_of_9", "pictures")))
    assert failure(left)["reason"] == "прочитаны первые 6 страниц из 9"


@pytest.mark.parametrize("text", ["", "текст"])
def test_an_empty_document_from_the_fallback_model_has_a_reason(monkeypatch, upright, text):
    world = World(monkeypatch, 1, text=text, main_text=LATE, main_page=LATE)
    monkeypatch.setattr(transport, "message_text", lambda answer: json.dumps({"docKind": "OTHER", "lines": []}))
    said = failure(world.read())
    assert said["reason"] == "модель не нашла ни шапки, ни строк" and [cause["code"] for cause in said["causes"]] == ["nothing_found"]
    # An old record that says no more than which model read it: no reason — no `failure`, never an empty one.
    assert failure(ScanReading(RecognisedUpd(), pages=(None,), causes=(Cause("read", "fallback", 1),))) is None


def test_what_is_asked_again_without_a_parameter_has_what_is_left(monkeypatch):
    now, given = [0.0], []

    def post(config, payload, timeout):
        given.append(round(timeout))
        now[0] += 40
        raise LlmError("HTTP 400: " + ", ".join(payload), status=400)

    monkeypatch.setattr(transport, "_post", post)
    options = {"response_format": 1, "temperature": 0, "reasoning_effort": "x", "max_tokens": 1}
    with pytest.raises(LlmError) as late:
        transport.complete(CONFIG, "m", [], options, 100, Calls(9), clock=lambda: now[0])
    assert given == [100, 60, 20] and late.value.code == "timeout"
    given.clear()
    with pytest.raises(LlmError) as over:
        transport.complete(CONFIG, "m", [], options, 1000, Calls(2), clock=lambda: now[0])
    assert given == [1000, 960] and over.value.code == "no_calls"
    given.clear()
    with pytest.raises(LlmError):
        transport.complete(CONFIG, "m", [], options, 100)  # the other readers: as before
    assert given == [100] * 5


def test_the_other_readers_ask_as_before(monkeypatch):
    world = World(monkeypatch, 1, main_text=LATE, fallback_text=LATE)
    transport.ask(CONFIG, [{"content": "x"}], {}, deadline=200, label="КП", clock=lambda: world.now)
    assert world.log == [("main", "text", 0, 120), ("main", "text", 120, 80)]
    world = World(monkeypatch, 1, main_text=LATE, fallback_text=LATE)
    reading = reader.read_closing(CONFIG, text="текст", pictures=lambda: pytest.fail("no pictures for the registry"), clock=lambda: world.now, budget=200)
    assert reading.source == "text" and not reading.read and len(world.log) == 2


# --- tesseract in time, partial drawings, a long text ---------------------------------------------------------------------

def test_tesseract_stops_in_time_and_the_unread_pages_are_named(monkeypatch):
    world = World(monkeypatch, 10, turning=0.0, ocr=30.0, main_page=503, fallback_page=503)
    reading = world.read()
    assert world.now == 220 and len(reading.lines) == 1, "the same row on every page read"
    late = [page for code, by, page in _codes(reading) if (code, by) == ("no_time", "tesseract")]
    assert late and late == list(range(late[0], 11)) and reading.failed
    assert any(cause.code == f"first_{late[0] - 1}_of_10" for cause in reading.causes)
    assert reading.warning.startswith("Модель распознавания не ответила: сервис распознавания неисправен, код 503")
    # The model read some pages, tesseract had time for one of the others.
    world = World(monkeypatch, 3, ocr=8.0)
    answers = iter([8, LATE, 8, LATE, 8])  # by calls: page 1; page 2 and its fallback; page 3 and its
    real = world.post
    monkeypatch.setattr(transport, "_post", lambda config, payload, timeout: (world.seconds.update(main_page=next(answers, 8), fallback_page=LATE), real(config, payload, timeout))[1])
    monkeypatch.setattr(scan_reading, "PROGRAMS_UNTIL", 210.0)
    reading = world.read()
    assert [bool(page) for page in reading.pages] == [True, False, False] and world.now <= 210
    assert reading.warning.startswith("Модель не прочитала стр. 2 (время ответа вышло) — они прочитаны запасным способом")
    assert "Стр. 3 не прочитаны (время ответа вышло; на запасной способ не хватило времени)" in reading.warning


def test_without_a_key_the_pages_tesseract_had_no_time_for_are_named(monkeypatch):
    """Ten pages at 30 s each: a scan, and an electronic PDF whose text layer gives a header and no rows."""
    for electronic in (False, True):
        world = World(monkeypatch, 10, ocr=30.0)
        if electronic:
            monkeypatch.setattr(scan_reading, "pdf_text", lambda content: "\n".join(ELECTRONIC))
        monkeypatch.setattr("app.modules.warehouse.receipt_scan.pdf_text", lambda content: "")
        reading = read_scan(world.file, "application/pdf", LlmConfig())
        assert world.now == 220 and len(reading.lines) == 7 and reading.failed, "the rows of the pages read"
        assert _codes(reading) == [("no_time", "tesseract", page) for page in (8, 9, 10)] + [("first_7_of_10", "pictures", 0)]
        assert reading.warning == ("Время на документ вышло — скан прочитан запасным способом, сверьте строки. "
                                   "Прочитаны первые 7 страниц из 10 — остальное сверьте с документом")
        assert reading.engine == ("текст PDF · tesseract" if electronic else "tesseract")


def test_a_late_main_model_and_a_refusing_fallback_leave_tesseract_its_rows(monkeypatch):
    world = World(monkeypatch, 10, text="текст", ocr=30.0, main_text=LATE, fallback_text=429)
    monkeypatch.setattr(scan_reading, "pdf_text", lambda content: "\n".join(ELECTRONIC))
    reading = world.read()
    assert world.log == [("main", "text", 0, 120), ("fallback", "text", 120, 80)] and world.now == 220
    assert _codes(reading) == [("timeout", "main", 0), ("http_429", "fallback", 0)] + [("no_time", "tesseract", page) for page in range(3, 11)] + [
        ("first_2_of_10", "pictures", 0)]
    assert len(reading.lines) == 2 and reading.warning == (
        "Модель распознавания не ответила: основная — время ответа вышло; запасная — слишком много запросов, код 429 — скан прочитан "
        "запасным способом, сверьте строки. Прочитаны первые 2 страницы из 10 — остальное сверьте с документом")


def test_the_pages_of_a_partial_drawing_are_named_without_a_key_too(monkeypatch):
    world = World(monkeypatch, 12)
    whole = receipt_ocr.page_images
    monkeypatch.setattr(receipt_ocr, "page_images", lambda content, kind, folder: whole(content, kind, folder)[:7])
    monkeypatch.setattr("app.modules.warehouse.receipt_scan.pdf_text", lambda content: "")
    reading = read_scan(world.file, "application/pdf", LlmConfig())
    assert _codes(reading) == [("first_7_of_12", "pictures", 0)] and reading.warning.startswith("Прочитаны первые 7 страниц из 12")


def test_a_page_nobody_had_time_to_turn_is_not_read(monkeypatch):
    """The real turning, its program made up: tesseract cannot tell how a page lies, each try takes 12 s."""
    world = World(monkeypatch, 5, drawing=1.0)
    monkeypatch.setattr(receipt_ocr, "page_turn", doc_pages.page_turn)
    monkeypatch.setattr(doc_pages.shutil, "which", lambda name: f"/usr/bin/{name}")
    upright, runs = " ".join(["Продавец"] * 50).encode(), []

    def run(arguments, **options):
        runs.append(arguments)
        world.now += min(12.0, options["timeout"])
        if options["timeout"] < 12.0:
            raise subprocess.TimeoutExpired(arguments, options["timeout"])
        sideways = not arguments[1].endswith("-t270.png")  # it stands upright at the third try
        return subprocess.CompletedProcess(arguments, 0, b"" if sideways else upright, b"")

    monkeypatch.setattr(doc_pages.subprocess, "run", run)
    reading = world.read()  # 5 s of drawing, 48 s a page: the 100 s end inside the second one
    assert len(world.log) == 1 and len(reading.lines) == 2 and world.now < 240
    assert len(runs) == 8 and _codes(reading) == [("first_1_of_5", "pictures", 0)] and reading.warning.startswith("Прочитана первая страница из 5")
    world.now = 0.0
    monkeypatch.setattr(scan_reading, "DRAWN_IN", 8.0)
    nothing = world.read()
    assert ("no_time", "pictures", 0) in _codes(nothing) and "не открывается" not in nothing.warning


def test_a_page_whose_turns_were_cut_off_is_not_read_by_tesseract_either(monkeypatch):
    """Ten pages lying on their side, no key: noise as it lies, the text at the second turn; the time ends in the middle of page 8."""
    world = World(monkeypatch, 10, drawing=1.0)
    monkeypatch.setattr(receipt_ocr, "page_text", REAL_PAGE_TEXT)
    monkeypatch.setattr("app.modules.warehouse.receipt_scan.pdf_text", lambda content: "")
    upright_text = (f"{HEADER}\n{ROW}\n" + "Продавец " * receipt_ocr.UPRIGHT_WORDS).encode()

    def run(arguments, **options):
        world.now += min(9.5, options["timeout"])
        if options["timeout"] < 9.5:
            raise subprocess.TimeoutExpired(arguments, options["timeout"])
        return subprocess.CompletedProcess(arguments, 0, upright_text if arguments[1].endswith("-r270.png") else "шум на боку".encode(), b"")

    monkeypatch.setattr(doc_pages.subprocess, "run", run)
    reading = read_scan(world.file, "application/pdf", LlmConfig())
    assert world.now == 220 and _codes(reading) == [("no_time", "tesseract", page) for page in (8, 9, 10)] + [("first_7_of_10", "pictures", 0)]


def test_programs_are_cut_by_the_end_of_the_reading(monkeypatch):
    given = []

    def run(arguments, **options):
        given.append(options["timeout"])
        raise subprocess.TimeoutExpired(arguments, options["timeout"])

    now = [100.0]
    monkeypatch.setattr(doc_pages, "time", type("Time", (), {"monotonic": staticmethod(lambda: now[0])}))
    monkeypatch.setattr(doc_pages.subprocess, "run", run)
    with doc_pages.watch() as problems, doc_pages.until(130.0):
        with doc_pages.until(500.0):
            doc_pages._run(["/usr/bin/tesseract"])
        now[0] = 131.0
        doc_pages._run(["/usr/bin/tesseract"])
    doc_pages._run(["/usr/bin/pdftoppm"])
    assert given == [30.0, doc_pages.TIMEOUT] and problems == [("tesseract", "no_time")] * 2


@pytest.mark.parametrize(("drawn", "count", "code", "words"), [
    ((1, 2, 3, 4, 5, 6, 7), 12, "first_7_of_12", "прочитаны первые 7 страниц из 12"),
    ((1, 2, 4, 5, 6, 8, 9), 9, "without_3.7_of_9", "не прочитаны стр. 3, 7 из 9"),
    ((2, 3), 3, "without_1_of_3", "не прочитаны стр. 1 из 3"), ((1,), 2, "first_1_of_2", "прочитана первая страница из 2"),
])
def test_a_partial_drawing_is_never_whole(monkeypatch, drawn, count, code, words):
    def draw(content, folder):
        found = [folder / f"page-{number:02d}.png" for number in drawn]
        for page in found:
            page.write_bytes(_png())
        return found

    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    _service(monkeypatch, _reply(PAGE_1))
    reading = read_scan(_pages_pdf(count), "application/pdf", CONFIG)
    assert _codes(reading) == [(code, "pictures", 0)] and reading.failed and failure(reading)["reason"] == words
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "")
    _service(monkeypatch, 500, 500)
    assert {page for _, by, page in _codes(read_scan(_pages_pdf(count), "application/pdf", CONFIG)) if by == "main"} == set(drawn), "pages by their own numbers"


def test_a_page_whose_picture_is_cut_off_is_a_page_not_read(monkeypatch):
    def draw(content, folder):
        found = [folder / f"page-{number}.png" for number in (1, 2)]
        found[0].write_bytes(_png())
        found[1].write_bytes(_png()[:40])
        return found

    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    _service(monkeypatch, _reply(PAGE_1))
    reading = read_scan(_pages_pdf(2), "application/pdf", CONFIG)
    assert _codes(reading) == [("first_1_of_2", "pictures", 0)] and len(reading.lines) == 2


def test_a_long_text_is_cut_and_says_so(monkeypatch):
    monkeypatch.setattr(closing, "TEXT_LAYER_LIMIT", 300)
    _service(monkeypatch, _reply(PAGE_1))
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    [cause] = reading.causes
    assert cause.code.startswith("text_300_of_") and cause.by == "text" and reading.failed and reading.complete
    assert reading.warning.startswith("Прочитано начало текста: ") and reading.warning.endswith("% длинного документа — остальное сверьте с документом")
    monkeypatch.setattr(closing, "TEXT_LAYER_LIMIT", 60_000)
    assert read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG).causes == ()


def test_the_plan_is_what_the_screen_can_wait_for():
    plan = scan_reading.PLAN
    assert plan == Plan(total=200.0, fallback=60.0, share=0.4, calls=30)
    assert plan.total < scan_reading.PROGRAMS_UNTIL < 240 and scan_reading.DRAWN_IN < plan.total
