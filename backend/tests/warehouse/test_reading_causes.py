"""Why a УПД scan was not read (26.12.2026): the cause of every failed attempt is kept with the reading as a code, said in
Russian and returned by the API; the fallback model has time of its own; a failed reading is read again on demand, a job
a restart left without an answer is picked up. The service, the programs and the clock are made up."""

from __future__ import annotations

import io
import json
import subprocess
import threading
from datetime import timedelta
from io import BytesIO
from uuid import UUID, uuid4

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from sqlalchemy import select, update
from sqlalchemy.orm import sessionmaker

from app.modules.warehouse import receipt_llm, receipt_ocr, scan_jobs_api, scan_reading, scan_recognition
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, WarehouseReceiptFileRow
from app.modules.warehouse.receipt_scan import NO_TEXT, RecognisedUpd
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import (
    NO_HEADER, SPARE, ScanReading, failure, merge_readings, model_view, read_scan, reading_from_json, reading_json, reason,
)
from app.shared.clock import shop_ago, shop_now
from app.shared.doc_reader import pages as doc_pages
from app.shared.doc_reader import reader, transport
from app.shared.doc_reader.transport import Cause, LlmConfig, LlmError
from app.shared.identity import Actor
from app.shared.pdf_text import PdfLimitExceeded
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401  (fixture)
from tests.pdf_samples import identity_pdf
from tests.test_api_workers import two_processes  # noqa: F401  (fixture)
from tests.warehouse.test_receipt_llm import (  # noqa: F401  (fixtures)
    CONFIG, ELECTRONIC, KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand,
)
from tests.warehouse.test_scan_jobs import _claim, _new_job, queue  # noqa: F401  (fixture)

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
            import urllib.error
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
    content, kind = (_png(), "image/png") if document == "scan" else (identity_pdf(ELECTRONIC), "application/pdf")
    reading = read_scan(content, kind, CONFIG)

    by_page = {page: [] for page in ((0, 1) if document == "electronic" else (1,))}
    for kept, by, page in _codes(reading):
        if by in ("main", "fallback"):
            by_page[page].append((by, kept))
    for page, found in by_page.items():  # the text call, then the page: both models asked each time
        assert {(by, kept) for by, kept in found} == {("main", code), ("fallback", second[1])}, (page, found)
    rest = [(kept, by) for kept, by, _ in _codes(reading) if by not in ("main", "fallback")]
    assert rest == ([] if reads else [("no_rows", "text")] if document == "electronic" else [("ocr_empty", "tesseract")])

    said = words if words == second[2] else f"основная — {words}; запасная — {second[2]}"
    answered = {code, second[1]} <= {"not_json", "empty_answer"}
    lead = "Ответ модели распознавания не прочитан" if answered else "Модель распознавания не ответила"
    assert reading.warning == f"{lead}: {said}" + (SPARE if reads else "")
    told = failure(reading)
    assert told["reason"] == said and told["reread"] is True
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
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: ROW)
    _service(monkeypatch, 500, 500)
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    assert (reading.found.upd_number, reading.engine, len(reading.lines)) == ("А-17", "текст PDF · tesseract", 1)
    assert reading.warning.endswith(SPARE) and reading.failed
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: ROW)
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


# --- time -----------------------------------------------------------------------------------------------------------------

class Clock:
    """A made-up time: a call takes `seconds[model]`, cut by its own timeout."""

    def __init__(self, monkeypatch, **seconds):
        self.now, self.calls, self.seconds = 0.0, [], seconds
        monkeypatch.setattr(transport, "complete", self.complete)

    def __call__(self) -> float:
        return self.now

    def complete(self, config, model, messages, options, timeout):
        by = "main" if model == config.model else "fallback"
        kind = "text" if isinstance(messages[0]["content"], str) else "page"
        takes = self.seconds.get(f"{by}_{kind}", self.seconds.get(by, 5))
        self.calls.append((by, kind, round(timeout)))
        if isinstance(takes, str):  # an answer that is an error, at once
            self.now += 1
            raise LlmError(takes, status=503, retry=True)
        self.now += min(takes, timeout)
        if takes >= timeout:
            raise LlmError("нет ответа: timed out", retry=True, code="timeout")
        return {"choices": [{"message": {"content": json.dumps(PAGE_1)}}]}


def _closing(clock, text="", drawing=0.0, **more):
    def pictures():
        clock.now += drawing
        return [b"1"]

    return reader.read_closing(CONFIG, text=text, pictures=pictures, clock=clock, budget=200, fallback_time=transport.FALLBACK_TIME,
                               pages_after_text=True, **more)


def test_the_fallback_model_has_time_of_its_own(monkeypatch):
    clock = Clock(monkeypatch, main=999, fallback=70)
    reading = _closing(clock)
    assert clock.calls == [("main", "page", 120), ("fallback", "page", 80)] and reading.read and clock.now == 190
    clock = Clock(monkeypatch, main=999, fallback=999)
    reading = _closing(clock)
    assert [(cause.code, cause.by, cause.page) for cause in reading.causes] == [("timeout", "main", 1), ("timeout", "fallback", 1)] and clock.now == 200
    clock = Clock(monkeypatch, main="HTTP 503", fallback=30)  # a quick refusal is asked again, as before
    assert _closing(clock).read and [by for by, *_ in clock.calls] == ["main", "main", "fallback"]
    clock = Clock(monkeypatch, main=119)  # a slow answer is waited for as long as before
    assert _closing(clock).model == CONFIG.model and len(clock.calls) == 1


def test_a_text_no_model_answered_is_read_page_by_page_in_the_time_kept_for_it(monkeypatch):
    clock = Clock(monkeypatch, main_text=999, main_page=10)
    reading = _closing(clock, text="текст")
    assert clock.calls == [("main", "text", 120), ("main", "page", 48)] and reading.source == "pages" and reading.read
    assert [(cause.code, cause.by, cause.page) for cause in reading.causes] == [("timeout", "main", 0), ("no_time", "main", 0)]
    assert scan_reading.why(reading.causes) == "время ответа вышло", "what stopped it, not that nothing was left"
    clock = Clock(monkeypatch, main_text="HTTP 503", fallback_text=40)
    assert _closing(clock, text="текст").source == "text"
    clock = Clock(monkeypatch, main=999, fallback=999)  # slow drawing does not take the pages' minute
    reading = _closing(clock, text="текст", drawing=45)
    assert clock.now == 120 + 45 + 60 and {cause.page for cause in reading.causes} == {0, 1} and not reading.read


def test_the_other_readers_ask_as_before(monkeypatch):
    clock = Clock(monkeypatch, main=999, fallback=999)
    transport.ask(CONFIG, [{"content": "x"}], {}, deadline=200, label="КП", clock=clock)
    assert [(by, timeout) for by, _, timeout in clock.calls] == [("main", 120), ("main", 80)]
    clock = Clock(monkeypatch, main=999, fallback=999)
    reading = reader.read_closing(CONFIG, text="текст", pictures=lambda: pytest.fail("no pictures for the registry"), clock=clock, budget=200)
    assert reading.source == "text" and not reading.read


# --- read again, and a job without an answer ------------------------------------------------------------------------------

def _settings(admin):
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})


def _upload(admin) -> dict:
    job = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
    return admin.get(f"/api/stock/receipts/scan-jobs/{job['id']}").json()


def _again(admin, link: str):
    return admin.post("/api/stock/receipts/scan-reread", headers=_csrf(admin), json={"file": link})


def _file(sessions, link: str) -> str:
    with sessions() as session:
        return session.scalar(select(WarehouseReceiptFileRow.recognition).where(WarehouseReceiptFileRow.id == UUID(link.rsplit("/", 1)[1])))


def test_a_failed_reading_is_read_again_on_the_same_file(stand, api):  # noqa: F811
    admin, sessions = stand
    _settings(admin)
    api(500, 500, 500, _reply(PAGE_1))
    first = _upload(admin)
    failed = first["result"]["failure"]
    assert failed["reason"] == "сервис распознавания неисправен, код 500" and failed["reread"] is True and first["result"]["lines"] == []
    link = first["scan_file"]
    second = _again(admin, link)
    assert second.status_code == 200, second.text
    assert second.json()["id"] != first["id"] and second.json()["recognising"] is True and second.json()["scan_file"] == link
    done = admin.get(f"/api/stock/receipts/scan-jobs/{second.json()['id']}").json()["result"]
    assert done["recognised"]["upd_number"] == "А-17" and len(done["lines"]) == 2 and "failure" not in done
    kept = json.loads(_file(sessions, link))
    assert "causes" not in kept and "reread" not in kept and len(kept["lines"]) == 2
    assert admin.get(f"/api/stock/receipts/scan-jobs/{first['id']}").json()["result"] == first["result"], "the first answer stays what it was"


def test_a_worse_second_reading_leaves_the_first(stand, api, monkeypatch):  # noqa: F811
    admin, sessions = stand
    _settings(admin)
    api(_reply(PAGE_1), 429, 429, 429)
    first = _upload(admin)
    kept = _file(sessions, first["scan_file"])
    again = _again(admin, first["scan_file"]).json()
    result = admin.get(f"/api/stock/receipts/scan-jobs/{again['id']}").json()["result"]
    assert result["note"].startswith("Прочитать заново не удалось (слишком много запросов, код 429) — показано прежнее чтение. Строки прочитаны")
    assert result["lines"] == first["result"]["lines"] and _file(sessions, first["scan_file"]) == kept, "to the byte"

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    again = _again(admin, first["scan_file"]).json()
    result = admin.get(f"/api/stock/receipts/scan-jobs/{again['id']}").json()["result"]
    assert "ошибка сервера при чтении" in result["note"] and _file(sessions, first["scan_file"]) == kept


def test_two_presses_are_one_reading_and_a_lost_reread_still_reads_anew(stand, api, monkeypatch):  # noqa: F811
    admin, _sessions = stand
    _settings(admin)
    fake = api(500, 500, 500, _reply(PAGE_1))
    link = _upload(admin)["scan_file"]
    original = scan_jobs_api.recognise_job
    monkeypatch.setattr(scan_jobs_api, "recognise_job", lambda *args: None)  # the process died
    one, two = _again(admin, link).json(), _again(admin, link).json()
    assert one["id"] == two["id"] and one["recognising"] and len(fake.requests) == 3
    monkeypatch.setattr(scan_jobs_api, "recognise_job", original)
    admin.get(f"/api/stock/receipts/scan-jobs/{one['id']}")  # the poll starts it again
    assert admin.get(f"/api/stock/receipts/scan-jobs/{one['id']}").json()["result"]["recognised"]["upd_number"] == "А-17"
    assert len(fake.requests) == 4, "read once, not taken from the failed reading"


def test_what_cannot_be_read_again_is_refused(stand):  # noqa: F811
    admin, sessions = stand
    assert _again(admin, "/api/stock/receipts/files/" + str(uuid4())).status_code == 404
    assert _again(admin, "https://example.test/1").status_code == 404
    link = _upload(admin)["scan_file"]
    with sessions() as session:
        session.execute(update(WarehouseReceiptFileRow).values(content_type="application/xml"))
        session.commit()
    refused = _again(admin, link)
    assert refused.status_code == 422 and refused.json()["detail"] == scan_recognition.NOT_A_SCAN
    assert admin.post("/api/stock/receipts/scan-reread", json={"file": link}).status_code == 403, "no CSRF, no reading"


def test_a_crash_says_so(stand, monkeypatch):  # noqa: F811
    admin, sessions = stand

    def broken(*args):
        raise RuntimeError(f"boom {KEY}")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    done = _upload(admin)
    assert done["result"]["note"] == scan_recognition.FAILED and KEY not in json.dumps(done)
    assert done["result"]["failure"] == {"reason": "ошибка сервера при чтении", "reread": True, "causes": [
        {"code": "crashed", "by": "server", "page": 0, "reason": "ошибка сервера при чтении"}]}
    assert _file(sessions, done["scan_file"]) == "", "nothing kept: a merge or a second look reads it"


def _lost_job(admin, sessions, monkeypatch, age: timedelta) -> str:
    original = scan_jobs_api.recognise_job
    monkeypatch.setattr(scan_jobs_api, "recognise_job", lambda *args: None)
    job = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
    monkeypatch.setattr(scan_jobs_api, "recognise_job", original)
    with sessions() as session:
        session.execute(update(ScanJobRow).where(ScanJobRow.id == UUID(job["id"])).values(finished_at=shop_ago(shop_now(), age)))
        session.commit()
    return job["id"]


def test_a_job_a_restart_left_without_an_answer_is_picked_up_once(stand, api, monkeypatch):  # noqa: F811
    from app.main import app

    admin, sessions = stand
    _settings(admin)
    fake = api(_reply(PAGE_1))
    factory = app.state.warehouse_uow_factory
    monkeypatch.setattr(scan_recognition, "_last_look", [0.0])
    clock = lambda at: lambda: at  # noqa: E731
    look = lambda at: scan_recognition.pick_up_lost(factory, scan_recognition.ScanSources(warehouse=factory), shop_now(), clock(at))  # noqa: E731
    for age in (timedelta(minutes=5), timedelta(days=8)):  # still being read; nobody's any more
        _lost_job(admin, sessions, monkeypatch, age)
    assert look(100.0) is None
    lost = _lost_job(admin, sessions, monkeypatch, timedelta(minutes=30))
    assert look(130.0) is None, "one look a minute"
    assert str(look(161.0)) == lost and len(fake.requests) == 1
    assert look(300.0) is None and len(fake.requests) == 1
    with sessions() as session:
        assert json.loads(session.get(ScanJobRow, UUID(lost)).result)["recognised"]["upd_number"] == "А-17"


def test_the_agents_poll_is_what_picks_it_up(queue, monkeypatch):  # noqa: F811
    called = []
    monkeypatch.setattr(scan_jobs_api, "pick_up_lost", lambda *args: called.append(args))
    admin, agent, _clock, _sessions = queue
    job = _new_job(admin)  # the agent's PC is known to the server
    assert _claim(agent) == job and len(called) == 1


def test_two_processes_asking_at_once_queue_one_reading(two_processes):  # noqa: F811
    first, second = two_processes
    file_id, now = uuid4(), shop_now()
    kept = reading_json(ScanReading(RecognisedUpd(), note=NO_TEXT, causes=(Cause("timeout", "main", 1),)))
    with first.begin() as connection:
        connection.execute(WarehouseReceiptFileRow.__table__.insert().values(
            id=file_id, file_name="upd.pdf", content_type="application/pdf", size=3, content=b"%PD", uploaded_by="Агент", uploaded_at=now, recognition=kept))
        connection.execute(ScanJobRow.__table__.insert().values(
            id=uuid4(), status="done", requested_by="Кладовщик", created_at=now, claimed_at=now, finished_at=now, file_id=file_id, error="", result="{}"))
    factories = [(lambda sessions=sessionmaker(bind=engine, expire_on_commit=False): SqlAlchemyWarehouseUnitOfWork(sessions)) for engine in (first, second)]
    start, jobs = threading.Barrier(2, timeout=10), []

    def press(index: int) -> None:
        start.wait()
        jobs.append(scan_recognition.reread(factories[index](), file_id, Actor(id=uuid4(), name="Кладовщик", department="Склад"), now).id)

    threads = [threading.Thread(target=press, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert len(jobs) == 2 and jobs[0] == jobs[1]
    with first.connect() as connection:
        waiting = connection.execute(select(ScanJobRow.id).where(ScanJobRow.file_id == file_id, ScanJobRow.result == "")).scalars().all()
        assert waiting == [jobs[0]]
        marked = json.loads(connection.execute(select(WarehouseReceiptFileRow.recognition)).scalar_one())
        assert marked.pop("reread") == str(jobs[0]) and marked == json.loads(kept)
