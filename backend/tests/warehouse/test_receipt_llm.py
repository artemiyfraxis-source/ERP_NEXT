"""A paper УПД read by a vision model over an OpenAI-compatible API (owner 26.10.2026: «давай сразу апи») — since
26.10.2026 by the ERP's one document reader (`app.shared.doc_reader`: Roller_Buyer's prompt and checks on this
transport), whose answer per page is the CLOSING task's (docKind, number, sellerName, basis, paymentDoc, lines with
seq / article / qty / unit / money and the warehouse fields).

The HTTP calls go to a fake `urlopen`; the scans are blank pictures, the model's answers made up (no real ИНН).
Tesseract stays the fallback, the key is set by the administrator and never leaves the server."""

import base64
import io
import json
import logging
import subprocess
import threading
import urllib.error
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.warehouse import receipt_llm, receipt_ocr
from app.modules.warehouse.receipt_scan import NO_TEXT, PARTLY, RecognisedUpd, parse_upd_text, prd_refs
from app.modules.warehouse.scan_reading import (
    PAGES_FAILED, ScanReading, merge_readings, merge_sheets, model_view, read_scan, reading_from_json, reading_json,
)
from app.modules.warehouse.upd_lines import item_line, line_answer
from app.shared.doc_reader import pages as doc_pages
from app.shared.doc_reader import transport
from app.shared.doc_reader.closing import closing_doc
from app.shared.http_auth import Principal, authenticated_principal
from tests.access_levels import principal_as
from tests.pdf_samples import identity_pdf
from tests.identity.test_api_tokens import _csrf, _login, tokens_api  # noqa: F401  (fixture)

KEY = "sk-test-0123456789-secret-AbCd"
BROKEN = "Модель распознавания не ответила: сервис распознавания неисправен, код 500"
SPARE = " — скан прочитан запасным способом, сверьте строки"
SETTINGS = "/api/stock/receipts/llm-settings"
CONFIG = receipt_llm.LlmConfig(base_url="https://llm.example.test/v1", api_key=KEY)
PAGE_1 = {
    "docKind": "UPD", "number": "А-17", "date": "2026-10-20", "sellerName": "ООО «Пример Кабель»",
    "sellerInn": "7701234560", "basis": "Счет № 45 от 01.10.2026; Договор поставки № 7 от 01.01.2026",
    "paymentDoc": None,
    "lines": [
        {"seq": 1, "article": "00-0001", "name": "Маркировочная трубка МТ-2К 6,4/3,2мм белая (в рулоне 100 м)",
         "unitCode": "796", "unit": "шт", "qty": 3, "price": 500, "net": 1500, "vatRate": "22%", "vat": 330,
         "gross": 1830},
        {"seq": 2, "article": "00-0002", "name": "Тр-1090EW Самоклеющаяся лента, 9мм*16м, белая", "unit": "шт",
         "qty": 2, "price": 100, "net": 200, "vatRate": "22%", "vat": 44, "gross": 244},
    ],
}
PAGE_2 = {
    "docKind": "UPD", "number": None, "date": None, "sellerName": None, "sellerInn": None, "totalGross": 2440,
    "lines": [{"seq": 3, "article": "00-0003", "name": "Кабель UTP 4x2x0,5 в бухте 305 м", "unit": "м", "qty": 305,
               "price": 1, "net": 305, "vatRate": "22%", "vat": 61, "gross": 366}],
}


def _reply(data: dict, fenced: bool = False) -> bytes:
    text = json.dumps(data, ensure_ascii=False)
    if fenced:
        text = f"```json\n{text}\n```"
    return json.dumps({
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 5800, "completion_tokens": 400, "total_tokens": 6200},
    }).encode()


class FakeApi:
    """`urlopen` of the relay: each call takes the next planned answer (bytes — 200, int — that HTTP status,
    Exception — raised); the requests are kept."""

    def __init__(self, *plan):
        self.plan = list(plan)
        self.requests: list[dict] = []
        self.lock = threading.Lock()

    def __call__(self, request, timeout):
        with self.lock:
            body = json.loads(request.data.decode())
            self.requests.append({"url": request.full_url, "body": body, "timeout": timeout,
                                  "auth": request.get_header("Authorization")})
            step = self.plan.pop(0) if self.plan else _reply(PAGE_1)
        if callable(step) and not isinstance(step, type):
            step = step(body)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, int):
            raise urllib.error.HTTPError(request.full_url, step, "error", {},
                                         io.BytesIO(f"upstream failed for Bearer {KEY}".encode()))
        return io.BytesIO(step)


@pytest.fixture()
def api(monkeypatch):
    def install(*plan) -> FakeApi:
        fake = FakeApi(*plan)
        monkeypatch.setattr(receipt_llm.urllib.request, "urlopen", fake)
        return fake

    return install


def _deadline() -> float:
    return 10_000.0


def _clock() -> float:
    return 0.0


# --- the client ---------------------------------------------------------------------------------------------------


def test_a_page_goes_with_the_prompt_the_key_and_the_measured_parameters(api):
    fake = api(_reply(PAGE_1))
    answer = receipt_llm.read_page(CONFIG, b"jpeg-bytes", 1, _deadline(), _clock)
    assert answer.data == PAGE_1 and answer.model == "gpt-5.6-luna"
    [sent] = fake.requests
    assert sent["url"] == "https://llm.example.test/v1/chat/completions" and sent["auth"] == f"Bearer {KEY}"
    body = sent["body"]
    assert (body["model"], body["temperature"], body["reasoning_effort"]) == ("gpt-5.6-luna", 0, "medium")
    assert body["response_format"] == {"type": "json_object"} and sent["timeout"] == 120
    text, picture = body["messages"][0]["content"]
    assert text["text"] == receipt_llm.PROMPT and "переписывай посимвольно" in text["text"]
    assert "ОДНА страница документа" in text["text"] and "paymentDoc" in text["text"], "the reader's page task"
    assert picture["image_url"]["url"].startswith("data:image/jpeg;base64,")


@pytest.mark.parametrize("content", [
    "```json\n{\"upd_number\": \"5\", \"lines\": []}\n```",
    "Вот JSON: {\"upd_number\": \"5\", \"lines\": []} — готово",
    [{"type": "text", "text": "{\"upd_number\": \"5\", \"lines\": []}"}],
])
def test_the_answer_is_read_in_fences_with_chatter_and_in_parts(content):
    answer = {"choices": [{"message": {"content": content}}]}
    assert receipt_llm.parse_answer(receipt_llm.message_text(answer)) == {"upd_number": "5", "lines": []}
    with pytest.raises(receipt_llm.LlmError):
        receipt_llm.parse_answer("не JSON")


def test_5xx_is_retried_once_then_the_fallback_model_reads_the_page(api, monkeypatch):
    fake = api(502, TimeoutError("timed out"), _reply(PAGE_1, fenced=True))
    logger, records = logging.getLogger(transport.__name__), []  # the call moved to the shared reader
    handler = logging.Handler(logging.INFO)
    handler.emit = lambda record: records.append(record.getMessage())  # type: ignore[method-assign]
    monkeypatch.setattr(logger, "disabled", False)  # another test's logging config may have switched it off
    level = logger.level
    logger.setLevel(logging.INFO)  # setLevel, not the attribute: it clears the logger's enabled-for cache
    logger.addHandler(handler)
    try:
        answer = receipt_llm.read_page(CONFIG, b"jpeg", 2, _deadline(), _clock)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    log = "\n".join(records)
    assert [request["body"]["model"] for request in fake.requests] == ["gpt-5.6-luna", "gpt-5.6-luna",
                                                                       "gemini-3.8-flash"]
    assert answer.data == PAGE_1 and answer.model == "gemini-3.8-flash"
    assert "gemini-3.8-flash, стр. 2" in log and "токенов 6200" in log and "HTTP 502" in log
    assert KEY not in log, "the key never reaches the log, not even from an echoing error body"


def test_a_4xx_goes_straight_to_the_fallback_and_a_dropped_parameter_is_asked_again(api):
    rejects_format = urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(b'{"error": "response_format unsupported"}'))
    fake = api(rejects_format, _reply(PAGE_2))
    answer = receipt_llm.read_page(CONFIG, b"jpeg", 1, _deadline(), _clock)
    assert answer.data == PAGE_2 and len(fake.requests) == 2
    assert "response_format" not in fake.requests[1]["body"] and fake.requests[1]["body"]["model"] == "gpt-5.6-luna"

    fake = api(401, _reply(PAGE_2))
    assert receipt_llm.read_page(CONFIG, b"jpeg", 1, _deadline(), _clock).model == "gemini-3.8-flash"
    assert len(fake.requests) == 2, "a refused key is not retried on the same model"


def test_no_model_read_the_page_says_why_without_the_key(api):
    api(500, 500, 500)
    answer = receipt_llm.read_page(CONFIG, b"jpeg", 1, _deadline(), _clock)
    assert answer.data is None and "HTTP 500" in answer.error and KEY not in answer.error and "***" in answer.error


def test_the_document_budget_stops_calls_that_cannot_finish(api):
    fake = api()
    answer = receipt_llm.read_page(CONFIG, b"jpeg", 1, deadline=3.0, clock=_clock)
    assert answer.data is None and fake.requests == []


def test_pages_go_in_parallel_and_come_back_in_page_order(api):
    started = threading.Barrier(3, timeout=5)

    def page(body):
        started.wait()  # three calls at once — or the barrier times out
        return _reply(PAGE_2 if body["messages"][0]["content"][1]["image_url"]["url"].endswith("Mg==") else PAGE_1)

    api(page, page, page)
    answers = receipt_llm.read_pages(CONFIG, [b"1", b"2", b"1"])
    assert [answer.page for answer in answers] == [1, 2, 3]
    assert [answer.data["lines"][0]["seq"] for answer in answers] == [1, 3, 1]


def test_config_env_wins_field_by_field_and_the_key_has_no_default():
    stored = {"base_url": "https://saved.example.test/v1", "api_key": "sk-saved-0123456789", "model": "",
              "effort": "low"}
    config = receipt_llm.llm_config(stored, environ={"ERP_UPD_LLM_MODEL": "env-model"})
    assert (config.base_url, config.api_key, config.model, config.fallback_model, config.effort) == (
        "https://saved.example.test/v1", "sk-saved-0123456789", "env-model", "gemini-3.8-flash", "low")
    assert receipt_llm.llm_config({}, environ={}).ready is False
    assert receipt_llm.llm_config({}, environ={"ERP_UPD_LLM_API_KEY": KEY}).base_url == "https://api.relaymodels.com/v1"
    assert receipt_llm.env_fields({"ERP_UPD_LLM_API_KEY": KEY, "ERP_UPD_LLM_EFFORT": " "}) == ["api_key"]
    assert KEY not in repr(receipt_llm.llm_config({"api_key": KEY}, environ={}))
    assert receipt_llm.key_hint(KEY) == "sk-te…AbCd" and receipt_llm.key_hint("short") == "…"


# --- lines and pages ----------------------------------------------------------------------------------------------


def test_model_rows_become_warehouse_lines_pack_only_when_said_in_words():
    lines = receipt_llm.reading_lines(closing_doc([PAGE_1, PAGE_2]))
    assert [(line.article, line.quantity, line.unit, line.packs, line.supplier_code, line.number) for line in lines] == [
        ("МТ-2К 6,4/3,2 белая", Decimal(300), "м", Decimal(3), "00-0001", "1"),  # 3 рулона × 100 м
        ("Тр-I090EW", Decimal(2), "шт", None, "00-0002", "2"),  # «9мм*16м» is the tape's size: 2 шт stay 2 шт
        ("", Decimal(305), "м", Decimal(1), "00-0003", "3"),
    ]
    assert lines[0].name == "Маркировочная трубка МТ-2К 6,4/3,2мм белая (в рулоне 100 м)", "the name as printed"
    assert lines[1].name.startswith("Тр-I090EW "), "the OCR I↔1 fix of the code stays"
    odd = receipt_llm.reading_lines(closing_doc([{"lines": [
        {"name": "", "article": ""}, "x", {"name": "Хомут", "qty": None, "unitCode": ""}]}]))
    assert [(line.name, line.quantity, line.unit) for line in odd] == [("Хомут", None, "шт")]


def test_the_header_of_a_reading_invoice_only_from_the_basis_prd_only_from_the_payment_line():
    found = receipt_llm.reading_header(closing_doc([{**PAGE_1, "sellerInn": "77 0123 4560", "date": "20.10.2026"}]))
    assert found == RecognisedUpd(supplier="ООО «Пример Кабель»", inn="7701234560", upd_number="А-17",
                                  upd_date=date(2026, 10, 20), invoice_number="45", invoice_date=date(2026, 10, 1))
    contract = receipt_llm.reading_header(closing_doc([{**PAGE_1, "basis": "Договор поставки № 7 от 01.01.2026"}]))
    assert (contract.invoice_number, contract.invoice_date) == ("", None), "a contract is not the delivery's invoice"
    assert receipt_llm.reading_header(closing_doc([{"sellerInn": "123", "date": "вчера"}])) == RecognisedUpd()


def test_pages_merge_header_first_lines_in_order_a_repeated_sheet_once():
    one, two = model_view([PAGE_1], engine="gpt-5.6-luna"), model_view([PAGE_2], engine="gpt-5.6-luna")
    merged = merge_readings([one, two, two])
    assert merged.found.upd_number == "А-17" and merged.note == ""
    assert [line.number for line in merged.lines] == ["1", "2", "3"]
    assert merged.pages == (PAGE_1, PAGE_2, PAGE_2), "the sheets' pages kept for the registry"
    late = merge_readings([two, one])
    assert late.found.supplier == "ООО «Пример Кабель»", "the header from the first page that has it"
    same_name = item_line("Хомут", Decimal(1), "шт", number="7")
    other_row = item_line("Хомут", Decimal(1), "шт", number="8")
    assert len(merge_readings([ScanReading(RecognisedUpd(), (same_name, other_row))]).lines) == 2
    assert merge_readings([]).note == NO_TEXT
    assert merge_readings([ScanReading(RecognisedUpd(supplier="ООО Альфа"))]).note == PARTLY
    tesseract = ScanReading(RecognisedUpd(supplier="ООО Альфа"), (other_row,), engine="tesseract")
    mixed = merge_readings([one, tesseract])
    assert mixed.pages == () and len(mixed.lines) == 3, "a sheet without the model's pages: merged as before"


def test_a_reading_is_kept_as_json_and_read_back():
    reading = replace(model_view([PAGE_1, None]), warning="w", engine="m")
    assert reading_from_json(reading_json(reading)) == reading and reading.pages == (PAGE_1, None)
    assert reading_from_json("") is None and reading_from_json("{broken") is None
    assert reading_from_json(json.dumps({"found": {}, "lines": [{"unknown": 1}]})) is None


# --- what the model makes of a name (owner 26.10.2026: «и тип, и артикул, и наименование наше») ---------------------

TYPED = {"docKind": "UPD", "lines": [
    {"seq": 1, "article": "00-0001", "name": "Контакт обжимной SXH-001T-P0.6 (JST) упаковка 6000 шт",
     "unit": "шт", "qty": 1, "makerArticle": "SXH-001T-P0.6", "maker": "Jst", "itemType": " терминал ",
     "shortName": "Контакт обжимной JST SXH, 0,08–0,2 мм²"},
    {"seq": 2, "article": "00-0002", "name": "Маркировочная трубка МТ-2К 6,4/3,2мм белая (в рулоне 100 м)",
     "unit": "шт", "qty": 3, "makerArticle": "МТ-2К", "maker": None, "itemType": "Трубка какая-то",
     "shortName": "Трубка маркировочная 6,4/3,2 мм, белая"},
    {"seq": 3, "article": None, "name": "Хомут нейлоновый 2,5х100 белый", "unit": "упак", "qty": 2,
     "makerArticle": "HV-100", "maker": None, "itemType": None, "shortName": None},
]}


def test_the_prompt_asks_for_article_maker_type_from_the_stock_dictionary_and_our_short_name(api):
    fake = api(_reply(PAGE_1))
    receipt_llm.read_page(CONFIG, b"jpeg", 1, _deadline(), _clock, types=["Кабель", "Лента"])
    text = fake.requests[0]["body"]["messages"][0]["content"][0]["text"]
    for field in ("makerArticle", "maker", "itemType", "shortName", "paymentDoc", "basis", "totalGross", "vatRate"):
        assert field in text
    assert "ровно одно из: «Кабель»; «Лента»" in text and "Термоусадочная" not in text
    assert "К платёжно-расчётному документу" in text and "Основание передачи" in text
    assert "«Термоусадочная трубка»" in receipt_llm.PROMPT, "the canonical list by default"


def test_the_model_fields_of_a_row_type_only_from_the_dictionary_maker_normalised_article_first():
    first, second, third = receipt_llm.reading_lines(closing_doc([TYPED]), ["Терминал", "Кабель"])
    assert (first.article, first.short_name, first.item_type, first.manufacturer) == (
        "SXH-001T-P0.6", "Контакт обжимной JST SXH, 0,08–0,2 мм²", "Терминал", "JST")
    assert first.name.startswith("Контакт обжимной SXH-001T-P0.6"), "the printed name stays"
    # The rules read the same series code and added its size and colour: theirs wins.
    assert (second.article, second.item_type, second.quantity, second.unit) == (
        "МТ-2К 6,4/3,2 белая", "", Decimal(300), "м")
    # The model named a code the rules did not read: the model's.
    assert (third.article, third.short_name) == ("HV-100", "")
    answer = line_answer(first)
    assert (answer["name"], answer["upd_name"], answer["item_type"], answer["manufacturer"]) == (
        "Контакт обжимной JST SXH, 0,08–0,2 мм²", TYPED["lines"][0]["name"], "Терминал", "JST")
    assert line_answer(third)["name"] == "Хомут нейлоновый 2,5х100 белый", "no short name — the printed one"


def test_a_reading_without_the_new_fields_still_loads_and_answers_the_printed_name():
    old = {"found": {"supplier": "ООО Альфа", "upd_number": "5", "upd_date": "2026-10-20"},
           "lines": [{"article": "A-1", "name": "Разъём A-1", "quantity": "2", "unit": "шт", "invoice_quantity": "2",
                      "invoice_unit": "шт"}], "note": "", "warning": "", "engine": "gpt"}
    reading = reading_from_json(json.dumps(old))
    assert reading is not None and reading.found.prd_number == "" and reading.found.prd_date is None
    assert reading.pages == () and not reading.complete, "a reading kept before the document reader: no pages"
    [line] = reading.lines
    assert (line.short_name, line.item_type, line.manufacturer) == ("", "", "")
    assert line_answer(line)["name"] == line_answer(line)["upd_name"] == "Разъём A-1"
    lines = receipt_llm.reading_lines(closing_doc([PAGE_1]))
    assert all(line.short_name == line.item_type == line.manufacturer == "" for line in lines)
    typed = model_view([{**PAGE_1, "paymentDoc": "№ 916 от 19.10.2026, № 917 от 20.10.2026"}, TYPED])
    assert reading_from_json(reading_json(typed)) == typed


def test_the_payment_document_of_the_header():
    found = receipt_llm.reading_header(closing_doc([{**PAGE_1, "paymentDoc": "№ 916 от 19.10.2026, №917 от 20.10.2026"}]))
    assert (found.prd_number, found.prd_date) == ("916, 917", date(2026, 10, 19))
    assert (found.invoice_number, found.invoice_date) == ("45", date(2026, 10, 1)), "the invoice stays apart"
    assert receipt_llm.reading_header(closing_doc([PAGE_1])).prd_number == ""
    assert receipt_llm.payment_refs("916 от 19.10.2026") == ("916", date(2026, 10, 19)), "«№» left out"


def test_the_payment_document_by_rules_when_no_model_read_the_page():
    text = "\n".join([
        "Счет-фактура № 7 от 20.10.2026 (1)", "Основание передачи: Счёт № С-1 от 01.10.2026",
        "К платежно-расчетному документу N° 916 от 19 .10.2026, № 917 от 20.10.2026 (5)",
    ])
    found = parse_upd_text(text)
    assert (found.prd_number, found.prd_date, found.invoice_number) == ("916, 917", date(2026, 10, 19), "С-1")
    blank = parse_upd_text("К платёжно-расчётному документу № ______ от ________ (5)")
    assert (blank.prd_number, blank.prd_date) == ("", None)
    assert prd_refs("№ 12/А") == ("12/А", None)


# --- the whole file: upright pages, model, fallback ---------------------------------------------------------------

def _png() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("L", (300, 200), 255).save(buffer, "PNG")
    return buffer.getvalue()


def test_a_picture_is_turned_upright_and_read_by_the_model(api, monkeypatch):
    turns = []
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: turns.append(image.name) or 90)
    fake = api(_reply(PAGE_1))
    reading = read_scan(_png(), "image/png", CONFIG)
    assert turns == ["scan.png"] and len(fake.requests) == 1
    import base64

    from PIL import Image

    sent = fake.requests[0]["body"]["messages"][0]["content"][1]["image_url"]["url"].split(",", 1)[1]
    with Image.open(io.BytesIO(base64.b64decode(sent))) as picture:
        assert (picture.format, picture.mode, picture.size) == ("JPEG", "L", (200, 300)), "turned, grayscale"
    assert reading.found.upd_number == "А-17" and len(reading.lines) == 2 and reading.engine == "gpt-5.6-luna"
    assert reading.warning == ""


def test_a_page_no_model_read_goes_to_tesseract(api, monkeypatch):
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "Счет-фактура № 9 от 01.10.2026 (1)\nПродавец: ООО Бета")
    api(500, 500, 500)
    reading = read_scan(_png(), "image/png", CONFIG)
    assert (reading.found.upd_number, reading.found.supplier) == ("9", "ООО Бета")
    assert reading.warning == BROKEN + SPARE and reading.engine == "tesseract"


def test_without_a_key_the_scan_is_read_by_tesseract_as_before(api, monkeypatch):
    fake = api()
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "Продавец: ООО Альфа")
    reading = read_scan(_png(), "image/png", receipt_llm.LlmConfig())
    assert reading.found.supplier == "ООО Альфа" and reading.note == PARTLY and fake.requests == []


ELECTRONIC = [
    "Счет-фактура № А-17 от 20.10.2026 (1)", "Продавец: ООО «Пример Кабель» (2)",
    "ИНН/КПП продавца: 7701234560/770101001 (2б)", "Основание передачи: Счёт № 45 от 01.10.2026",
] + ["Маркировочная трубка термоусадочная белая в рулоне сто метров"] * 5


def test_an_electronic_pdf_is_one_text_call_of_the_reader_no_pictures(api, monkeypatch):
    monkeypatch.setattr(receipt_ocr, "page_images", lambda *args: pytest.fail("an electronic PDF needs no pictures"))
    fake = api(_reply({**PAGE_1, "lines": PAGE_1["lines"] + PAGE_2["lines"], "totalGross": 2440}))
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    [sent] = fake.requests
    prompt = sent["body"]["messages"][0]["content"]
    assert isinstance(prompt, str) and "Основание передачи: Счёт № 45 от 01.10.2026" in prompt
    assert "makerArticle" in prompt, "the warehouse fields are asked of a text reading too"
    assert reading.engine == "gpt-5.6-luna, текст PDF" and reading.found.invoice_number == "45"
    assert [line.supplier_code for line in reading.lines] == ["00-0001", "00-0002", "00-0003"]
    assert len(reading.pages) == 1 and reading.complete


def test_a_text_layer_the_model_did_not_read_falls_back_to_its_rules(api, monkeypatch):
    monkeypatch.setattr(receipt_ocr.shutil, "which", lambda name: None)  # no page to draw: the pages are not asked
    api(500, 500, 500)
    reading = read_scan(identity_pdf(ELECTRONIC), "application/pdf", CONFIG)
    assert (reading.found.upd_number, reading.engine, reading.warning) == ("А-17", "текст PDF", BROKEN)
    assert reading.pages == ()
    without_key = read_scan(identity_pdf(ELECTRONIC), "application/pdf", receipt_llm.LlmConfig())
    assert (without_key.found.upd_number, without_key.warning, without_key.pages) == (
        "А-17", "В тексте PDF не нашлось строк таблицы", ()), "a header without rows says so"


def test_a_page_no_model_read_is_read_by_tesseract_next_to_the_model_pages(api, monkeypatch, tmp_path):
    two = [tmp_path / "page-1.png", tmp_path / "page-2.png"]
    for page in two:
        page.write_bytes(_png())
    monkeypatch.setattr(receipt_ocr, "page_images", lambda content, kind, folder: two)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "1 Хомут нейлоновый 2,5х100 796 шт 5,000 10,00")
    monkeypatch.setattr(receipt_llm, "page_jpeg", lambda image, turn: image.name.encode())

    def by_page(body):  # the pages go in parallel: told apart by their picture, not by the order of the calls
        url = body["messages"][0]["content"][1]["image_url"]["url"]
        return _reply(PAGE_1) if url.endswith(base64.b64encode(b"page-1.png").decode()) else 401

    api(by_page, by_page, by_page)
    reading = read_scan(b"%PDF-1.4 scan", "application/pdf", CONFIG)
    assert reading.found.upd_number == "А-17" and reading.warning == PAGES_FAILED.format(pages="2", why="ключ не принят, код 401")
    assert [line.supplier_code for line in reading.lines][:2] == ["00-0001", "00-0002"] and len(reading.lines) == 3
    assert reading.pages == (PAGE_1, None) and not reading.complete, "the registry learns which page is missing"
    assert reading.engine == "gpt-5.6-luna · tesseract"


def test_orientation_by_tesseract_osd_else_by_the_words_read(monkeypatch, tmp_path):
    from PIL import Image

    image = tmp_path / "page.png"
    Image.new("L", (40, 20), 255).save(image)
    monkeypatch.setattr(receipt_ocr.shutil, "which", lambda name: f"/usr/bin/{name}")
    osd = "Page number: 0\nOrientation in degrees: 270\nRotate: 90\nOrientation confidence: 7.31\nScript: Cyrillic\n"
    monkeypatch.setattr(receipt_ocr.subprocess, "run",
                        lambda arguments, **options: subprocess.CompletedProcess(arguments, 0, osd.encode(), b""))
    assert receipt_ocr.page_turn(image) == 270, "«Rotate: 90» clockwise = Pillow's 270"

    words = " ".join(["Продавец Покупатель Количество"] * 20)

    def unsure(arguments, **options):
        if "0" in arguments and "--psm" in arguments and arguments[arguments.index("--psm") + 1] == "0":
            return subprocess.CompletedProcess(arguments, 0, b"Rotate: 180\nOrientation confidence: 0.4\n", b"")
        text = words if Path(arguments[1]).name.endswith("-t180.png") else "ii ~~"
        return subprocess.CompletedProcess(arguments, 0, text.encode(), b"")

    monkeypatch.setattr(receipt_ocr.subprocess, "run", unsure)
    assert receipt_ocr.page_turn(image) == 180, "an upside-down page found by the words it reads"
    monkeypatch.setattr(receipt_ocr.shutil, "which", lambda name: None)
    assert receipt_ocr.page_turn(image) == 0


# --- settings and the async screen --------------------------------------------------------------------------------


@pytest.fixture()
def stand(tokens_api, monkeypatch):  # noqa: F811
    for variable in receipt_llm.ENV.values():
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(receipt_ocr, "page_turn", lambda image: 0)
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")
    monkeypatch.setattr(receipt_ocr, "page_text", lambda image: "")
    monkeypatch.setattr(doc_pages, "_pdf_pages", _one_page)  # pdftoppm (the server image has it)
    return _login("admin"), tokens_api[0]


def _one_page(content: bytes, folder: Path) -> list[Path]:
    page = folder / "page-1.png"
    page.write_bytes(_png())
    return [page]


def test_the_key_is_write_only_and_the_journal_does_not_hold_it(stand):
    admin, _sessions = stand
    empty = admin.get(SETTINGS).json()
    assert (empty["key_set"], empty["key_hint"], empty["model"], empty["env"]) == (False, "", "", [])
    assert empty["defaults"] == {"base_url": "https://api.relaymodels.com/v1", "model": "gpt-5.6-luna",
                                 "fallback_model": "gemini-3.8-flash", "effort": "medium"}
    saved = admin.put(SETTINGS, headers=_csrf(admin), json={
        "base_url": "https://llm.example.test/v1", "model": "", "fallback_model": "", "effort": "", "api_key": KEY})
    assert saved.status_code == 200, saved.text
    assert KEY not in saved.text and saved.json()["key_hint"] == "sk-te…AbCd" and saved.json()["key_set"] is True
    assert saved.json()["effective"]["model"] == "gpt-5.6-luna"
    kept = admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "effort": "high"})
    assert kept.json()["key_set"] is True and kept.json()["effort"] == "high", "no key sent — the key is kept"
    assert KEY not in admin.get(SETTINGS).text
    journal = admin.get("/api/stock/journal").text
    assert "Распознавание УПД" in journal and "ключ API заменён" in journal and KEY not in journal
    for bad in ({"base_url": "ftp://x"}, {"effort": "max"}, {"api_key": "sk two words"}):
        assert admin.put(SETTINGS, headers=_csrf(admin), json=bad).status_code == 422, bad
    cleared = admin.put(SETTINGS, headers=_csrf(admin), json={"clear_key": True}).json()
    assert cleared["key_set"] is False and cleared["base_url"] == ""


def test_the_server_env_wins_and_is_shown(stand, monkeypatch):
    admin, _sessions = stand
    monkeypatch.setenv("ERP_UPD_LLM_API_KEY", KEY)
    view = admin.get(SETTINGS).json()
    assert view["env"] == ["api_key"] and view["key_set"] is True and KEY not in json.dumps(view)


def test_only_the_administrator_sees_and_sets_the_model(stand):
    storekeeper = Principal(actor=principal_as("storekeeper").actor, email="store@example.test",
                            roles=frozenset({"storekeeper"}), permissions={"warehouse": "edit"})
    app.dependency_overrides[authenticated_principal] = lambda: storekeeper
    try:
        client = TestClient(app)
        assert client.get(SETTINGS).status_code == 403
        assert client.put(SETTINGS, json={"api_key": KEY}).status_code == 403
        assert client.post(f"{SETTINGS}/check").status_code == 403
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)
    assert _login("operator").get(SETTINGS).status_code == 403


def test_check_calls_each_model_with_one_token(stand, api):
    admin, _sessions = stand
    assert admin.post(f"{SETTINGS}/check", headers=_csrf(admin)).json() == {"ok": False, "models": [],
                                                                             "error": "Ключ API не задан"}
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    fake = api(_reply({}), 401)
    checked = admin.post(f"{SETTINGS}/check", headers=_csrf(admin)).json()
    assert [(model["model"], model["ok"]) for model in checked["models"]] == [("gpt-5.6-luna", True),
                                                                               ("gemini-3.8-flash", False)]
    assert checked["ok"] is False and KEY not in json.dumps(checked)
    assert fake.requests[0]["body"]["max_tokens"] == 1


def test_file_scan_is_read_by_the_model_in_the_background_and_merged_from_kept_readings(stand, api):
    admin, _sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    fake = api(_reply(PAGE_1), _reply(PAGE_2))
    first = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")})
    assert first.status_code == 200 and first.json()["result"] is None and first.json()["recognising"] is True
    page_1 = admin.get(f"/api/stock/receipts/scan-jobs/{first.json()['id']}").json()["result"]
    assert page_1["recognised"]["upd_number"] == "А-17" and page_1["recognised"]["inn"] == "7701234560"
    assert [(line["quantity"], line["unit"], line["supplier_code"]) for line in page_1["lines"]] == [
        ("300", "м", "00-0001"), ("2", "шт", "00-0002")]
    assert page_1["note"] == "Строки прочитаны со скана (2) — сверьте артикулы и количество"
    second = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("2.png", _png(), "image/png")})
    page_2 = admin.get(f"/api/stock/receipts/scan-jobs/{second.json()['id']}").json()["result"]
    assert page_2["recognised"]["upd_number"] == "" and len(page_2["lines"]) == 1
    calls = len(fake.requests)

    merged = admin.post("/api/stock/receipts/scan-merge", headers=_csrf(admin),
                        json={"files": [page_1["scan_file"], page_2["scan_file"]]}).json()
    assert len(fake.requests) == calls, "the sheets are not read again"
    result = merged["result"]
    assert result["recognised"]["supplier"] == "ООО «Пример Кабель»"
    assert [line["supplier_code"] for line in result["lines"]] == ["00-0001", "00-0002", "00-0003"]
    assert KEY not in json.dumps(merged)


BILL = {"docKind": "OTHER", "number": "СЧ-900", "date": "2026-01-15", "sellerName": "ООО «Чужой»", "sellerInn": "7707083893",
        "basis": "Счет № 900 от 15.01.2026", "paymentDoc": "№ 5 от 01.01.2026", "totalGross": 999, "crossCheckTotal": 999, "lines": []}
BILL_ROW = {"seq": 1, "article": "Ч-1", "name": "Чужая позиция", "unit": "шт", "qty": 7, "price": 10, "net": 70, "vatRate": "22%", "vat": 15.4, "gross": 85.4}


@pytest.mark.parametrize("place", [0, 1, 2])
@pytest.mark.parametrize("rows", [0, 1])
def test_a_sheet_that_is_no_upd_is_named_and_the_others_are_read_without_it(place, rows):
    """A bill chosen with the sheets of a УПД (26.12.2026): first, between or last — its №, seller, basis, payment and totals
    never become the delivery's; a row it gave asks for its quantity; the УПД sheets read as without it."""
    alone = merge_readings([model_view([PAGE_1]), model_view([PAGE_2])])
    sheets, names = [model_view([PAGE_1]), model_view([PAGE_2])], ["упд-1.pdf", "упд-2.pdf"]
    sheets.insert(place, model_view([{**BILL, "lines": [BILL_ROW] * rows}]))
    names.insert(place, "счёт.pdf")
    merged = merge_sheets(sheets, names)
    assert merged.found == alone.found and (merged.note, merged.missing) == (alone.note, alone.missing)
    assert [line for line in merged.lines if line.name != "Чужая позиция"] == list(alone.lines)
    assert [line.check for line in merged.lines if line.name == "Чужая позиция"] == [f"лист {place + 1} — не УПД"] * rows
    assert merged.strangers.startswith(f"Лист {place + 1} «счёт.pdf» — не УПД: шапка с него не взята")
    assert ("подтвердите количество" in merged.strangers) is bool(rows)
    assert closing_doc(merged.pages).number == "А-17", "the registry takes the same document"
    assert reading_json(reading_from_json(reading_json(merged))) == reading_json(merged)


def test_sheets_that_may_be_no_upd_are_asked_about_never_left_out():
    upd, last = model_view([PAGE_1]), model_view([{"docKind": "UPD", "lines": []}])
    assert merge_sheets([upd, last], ["1.pdf", "подписи.pdf"]).strangers == "", "the signatures' sheet of the same УПД"
    silent = ScanReading(RecognisedUpd(), note=NO_TEXT)
    asked = merge_sheets([upd, silent], ["1.pdf", ""])
    assert asked.strangers == "Лист 2: ни шапки, ни строк УПД не нашлось — проверьте, тот ли это лист"
    assert asked.lines == upd.lines and asked.found == upd.found
    late = replace(silent, causes=(transport.Cause("timeout", "main", 1),))
    assert merge_sheets([upd, late], ["1.pdf", "2.pdf"]).strangers == "", "not read in time: the reading says that itself"
    assert merge_sheets([silent, silent], ["1.pdf", "2.pdf"]).strangers == ""
    bills = [model_view([BILL]), model_view([{**BILL, "number": "СЧ-901"}])]
    every = merge_sheets(bills, ["1.pdf", "2.pdf"])
    assert every.strangers == "Ни один лист не похож на УПД — проверьте, те ли это файлы" and every.found == merge_readings(bills).found


def test_sheets_that_are_all_upd_merge_to_the_byte_as_before():
    for sheets in ([model_view([PAGE_1]), model_view([PAGE_2])], [model_view([PAGE_1]), ScanReading(RecognisedUpd(), (item_line("Гайка", 5, "шт"),))]):
        assert reading_json(merge_sheets(sheets, ["1.pdf", "2.pdf"])) == reading_json(merge_readings(sheets))


def test_a_bill_among_the_files_is_named_above_the_table(stand, api):
    admin, _sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    api(_reply(BILL), _reply(PAGE_1))
    links = [admin.get("/api/stock/receipts/scan-jobs/" + admin.post(
        "/api/stock/receipts/scan", headers=_csrf(admin), files={"file": (name, _png(), "image/png")}).json()["id"]).json()["scan_file"]
        for name in ("счёт.png", "упд.png")]
    result = admin.post("/api/stock/receipts/scan-merge", headers=_csrf(admin), json={"files": links}).json()["result"]
    assert result["recognised"]["upd_number"] == "А-17" and result["recognised"]["supplier"] == "ООО «Пример Кабель»"
    assert [line["supplier_code"] for line in result["lines"]] == ["00-0001", "00-0002"]
    assert result["remark"].startswith("Лист 1 «") and "не УПД" in result["remark"]


def test_the_poll_never_reads_and_restarts_a_lost_reading(stand, api, monkeypatch):
    from app.modules.warehouse import scan_jobs_api

    admin, _sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    fake = api(_reply(PAGE_1))
    lost, original = [], scan_jobs_api.recognise_job
    monkeypatch.setattr(scan_jobs_api, "recognise_job", lambda *args: lost.append(args))  # the process died
    job = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")})
    job_id = job.json()["id"]
    waiting = admin.get(f"/api/stock/receipts/scan-jobs/{job_id}").json()
    assert (waiting["status"], waiting["recognising"], waiting["result"]) == ("done", True, None)
    assert waiting["scan_file"].startswith("/api/stock/receipts/files/") and fake.requests == []
    assert len(lost) == 2, "the poll restarts the reading as a background task, never inside itself"
    monkeypatch.setattr(scan_jobs_api, "recognise_job", original)
    first_poll = admin.get(f"/api/stock/receipts/scan-jobs/{job_id}").json()
    assert first_poll["result"] is None, "this poll answered before the reading ran"
    done = admin.get(f"/api/stock/receipts/scan-jobs/{job_id}").json()
    assert done["recognising"] is False and done["result"]["recognised"]["upd_number"] == "А-17"


def test_a_reading_that_crashes_stores_an_answer_that_asks_to_fill_by_hand(stand, monkeypatch):
    from app.modules.warehouse import scan_recognition

    admin, _sessions = stand

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    job = admin.post("/api/stock/receipts/scan", headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")})
    result = admin.get(f"/api/stock/receipts/scan-jobs/{job.json()['id']}").json()["result"]
    assert result["note"] == scan_recognition.FAILED and result["lines"] == []


def test_a_reading_with_a_gap_in_row_numbers_is_read_once_more_and_the_fuller_one_wins(api):
    """26.10, УПД № 6116: the model once glued rows 6 and 7 («1…6» of 7); the second reading had all of them."""
    glued = {"lines": [{"n": str(n), "name": f"Провод {n}", "quantity": "500.000"} for n in (1, 2, 3, 4, 5, 7)]}
    full = {"lines": [{"n": str(n), "name": f"Провод {n}", "quantity": "500.000"} for n in range(1, 8)]}
    fake = api(_reply(glued), _reply(full))
    answer = receipt_llm.read_page(CONFIG, b"jpeg", 1, _deadline(), _clock)
    assert answer.data == full and len(fake.requests) == 2
    assert receipt_llm.numbering_gap(glued) and not receipt_llm.numbering_gap(full)


def test_a_second_gappy_reading_keeps_the_first_and_stops():
    assert not receipt_llm.numbering_gap({"lines": [{"n": "8"}]}), "a continuation sheet starts anywhere"
    assert not receipt_llm.numbering_gap({"lines": [{"n": ""}, {"n": "2"}]})


def test_the_prompt_tells_lugs_from_terminals_and_a_seller_pack_code_from_an_article():
    prompt = receipt_llm.page_prompt()
    assert "«Наконечник» — НШВ" in prompt and "«Терминал» — обжимной контакт" in prompt
    assert "«VLnhv-6.0-12(100)» — не артикул" in prompt and "без количества в упаковке" in prompt


def test_the_documents_own_arithmetic_reaches_the_storekeeper():
    """`closing` checks quantity × price and the total; the receiving screen used to show nothing of it."""
    from app.modules.warehouse.scan_recognition import ScanSources, scan_answer

    first, second = PAGE_1["lines"]
    misread = {**PAGE_1, "lines": [first, {**second, "qty": 20}], "totalGross": 9999}
    reading = model_view([misread], engine="m")
    assert [line.check for line in reading.lines] == ["", "проверьте количество по документу"]
    assert reading.checks == ("Проверьте количество: 1 строка — кол-во × цена не равно сумме или прочитано не всё",)
    assert reading.missing == ("В документе 9 999,00 ₽, прочитано 2 строки / 2 074,00 ₽ — "
                               "сверьте строки и количества с документом")
    answer = scan_answer(ScanSources(), "/scan/1", reading)
    assert answer["note"].endswith(reading.checks[0]) and answer["missing"] == reading.missing
    assert [row.get("check", "") for row in answer["lines"]] == ["", "проверьте количество по документу"]
    assert [row["quantity"] for row in answer["lines"]][1] == "20", "the number stays: the price may be the misread one"

    assert reading_from_json(reading_json(reading)) == reading
    kept = json.loads(reading_json(reading))  # a reading kept before the checks
    del kept["checks"], kept["missing"]
    for line in kept["lines"]:
        line.pop("check", None)
    old = reading_from_json(json.dumps(kept))
    assert (old.checks, old.missing) == ((), "") and [line.check for line in old.lines] == ["", ""]

    right = model_view([{**PAGE_1, "totalGross": 2074}], engine="m")
    assert (right.checks, right.missing) == ((), "") and "Проверьте" not in scan_answer(ScanSources(), "/scan/1", right)["note"]
    plain = json.loads(reading_json(right))  # nothing to check: kept byte for byte as before the checks
    assert not {"checks", "missing"} & plain.keys() and all(not {"check", "fits"} & line.keys() for line in plain["lines"])
    assert merge_readings([reading, model_view([PAGE_2])]).checks[0] == reading.checks[0], "a merge checks anew"


def test_rows_missing_from_the_reading_are_counted_against_the_document():
    first, second = PAGE_1["lines"]
    gap = model_view([{**PAGE_1, "lines": [first, {**second, "seq": 4}], "totalGross": 2440.5}])
    assert gap.missing == ("В документе 4 строки / 2 440,50 ₽, прочитано 2 / 2 074,00 ₽ — "
                           "недостающие строки сверьте с документом")
    without_sums = [{**row, "seq": seq, "price": None, "net": None, "vat": None, "gross": None}
                    for row, seq in ((first, 1), (second, 3))]
    assert model_view([{**PAGE_1, "lines": without_sums}]).missing == (
        "В документе 3 строки, прочитано 2 — недостающие строки сверьте с документом. Цены или суммы не прочитаны ни в одной "
        "строке — сверьте количество каждой с документом")
    # «№ 110» of a two-row document is a misread number, not a hundred lost rows.
    assert model_view([{**PAGE_1, "lines": [first, {**second, "seq": 110}], "totalGross": 2074}]).missing == ""


@pytest.mark.parametrize(("row", "doubtful"), [
    ({"qty": 3, "price": 500, "net": 1500, "gross": 1830}, False),
    ({"qty": 3, "price": 610, "net": 1500, "gross": 1830}, True),  # equal to the sum with VAT, and no other row says so
    ({"qty": 3, "price": 500, "net": None, "gross": 1830}, False),  # only the sum with VAT is printed
    ({"qty": 1000, "price": 1.23, "net": 1229.51, "gross": 1500}, False),  # 1,50 ₽ with VAT; the price without it is rounded
    ({"qty": 3, "price": 500, "net": 1500.01, "gross": 1830.01}, False),
    ({"qty": 1259, "price": 10, "net": 12500, "gross": 15250}, True),  # 0,7 % off: the registry's 1 % lets it pass
    ({"qty": 5, "price": 500, "net": 12500, "gross": 15250}, True),  # «25» lost its «2»
    ({"qty": 3, "price": 500, "net": None, "gross": 18300}, True),
    ({"qty": 3, "price": None, "net": 1500, "gross": 1830}, False),  # nothing to compare with in the whole document:
    ({"qty": 3, "price": 500, "net": None, "gross": None}, False),  # one line above the table says so
    ({"qty": 2, "price": 100, "net": 122, "gross": 122, "vatRate": "без НДС"}, True),
])
def test_a_quantity_is_doubtful_only_when_no_printed_sum_agrees(row, doubtful):
    page = {"docKind": "UPD", "lines": [{"seq": 1, "name": "Разъём A-1", "unit": "шт", "vatRate": "22%", **row}]}
    [line] = model_view([page]).lines
    assert bool(line.check) is doubtful
