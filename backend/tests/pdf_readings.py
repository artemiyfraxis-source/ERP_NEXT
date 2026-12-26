"""What each reader of the ERP makes of a PDF, as fingerprints: the fields without the remark on unknown codes. Runs on this
code and on `main`'s alike (`make_pdf_goldens.py`)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from datetime import date
from typing import Any

from app.modules.procurement.document_items import read_supplier_document
from app.modules.procurement.invoice_file import recognise_invoice_file
from app.modules.purchasing import quote_import as qi
from app.modules.warehouse import receipt_ocr
from app.modules.warehouse.scan_reading import read_scan
from app.modules.warehouse.scan_recognition import ScanSources, scan_answer
from app.shared.pdf_layout import pdf_layout
from app.shared.pdf_text import pdf_text

READERS = ("УПД", "счёт", "КП")
REMARK = re.compile(r"(?:\. |; )?В файле есть знаки без расшифровки \([^)]*\) — сверьте [а-я ]+ с документом")


def read(content: bytes, reader: str) -> list:
    if reader == "УПД":  # and the text of the kinds no fields are read of: payment orders, quality documents
        receipt_ocr.ocr_text, kept = (lambda *_: ""), receipt_ocr.ocr_text
        try:
            reading = read_scan(content, "application/pdf", None)
        finally:
            receipt_ocr.ocr_text = kept
        layout = pdf_layout(content)
        reading, answer = without_causes(reading, scan_answer(ScanSources(), "/scan/1", reading))
        return [reading, answer, pdf_text(content), layout.text, layout.pages]
    if reader == "счёт":
        return [recognise_invoice_file(content), read_supplier_document("s.pdf", content, "invoice")]
    text = qi.text_layer(content)
    return [read_supplier_document("s.pdf", content, "kp"), text, qi.read_header(text, date(2026, 12, 24)), qi.read_rows(text)]


def without_causes(reading: Any, answer: dict) -> tuple[Any, dict]:
    """What was read, without why the rest was not (26.12.2026, `test_reading_causes.py` checks that): the codes, `failure` of
    the answer and the sentence made of them — exactly it, wherever it stands in the note. A reading without causes, and
    any reading of `main` before them, is left as it is."""
    if not getattr(reading, "causes", ()):
        return reading, answer
    said, note = reading.warning, answer["note"]
    parts = [said, f"{said}. ", f". {said}"]
    stripped = next((note.replace(part, "", 1) for part in (parts[2], parts[1], parts[0]) if part in note), note) if said else note
    return dataclasses.replace(reading, causes=(), warning=""), {
        **{key: item for key, item in answer.items() if key != "failure"}, "note": stripped}


def plain(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = {item.name: getattr(value, item.name) for item in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(key): plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value if isinstance(value, (str, int, float, bool, type(None))) else str(value)


def remarks(value: Any) -> list[str]:
    """Every sentence about unknown codes in an answer."""
    if isinstance(value, dict):
        return [found for item in value.values() for found in remarks(item)]
    if isinstance(value, list):
        return [found for item in value for found in remarks(item)]
    return [found.lstrip(".; ") for found in REMARK.findall(value)] if isinstance(value, str) else []


def fields(value: Any) -> Any:
    """The answer without the remark, wherever it stands."""
    if isinstance(value, dict):
        return {key: fields(item) for key, item in value.items() if key not in ("undecoded", "remark")
                and not (key == "maker_printed" and item is False or key == "causes" and item == [])}  # newer than the goldens
    if isinstance(value, list):
        return [fields(item) for item in value if not (isinstance(item, str) and item and not REMARK.sub("", item))]
    return REMARK.sub("", value) if isinstance(value, str) else value


def fingerprint(answer: Any) -> str:
    return hashlib.sha256(json.dumps(fields(answer), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:12]
