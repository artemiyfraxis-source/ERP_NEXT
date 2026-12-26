"""«ARTICLE@MAKER» on every path that gives «Поставка» a line: the model, a PDF's text, tesseract, an ЭДО file and the
rows of the purchasing registry. The row and its `original` never disagree about the article."""

from datetime import date
from decimal import Decimal

import pytest

from app.modules.warehouse import receipt_llm, scan_reading, scan_recognition
from app.modules.warehouse.receipt_scan import RecognisedUpd
from app.modules.warehouse.scan_reading import ScanReading
from app.modules.warehouse.scan_recognition import ScanSources, edo_answer, scan_answer
from app.modules.warehouse.upd_lines import item_line
from app.shared.doc_reader import closing
from app.workflows.edo_receipt import EdoDelivery, EdoItem

CELL = "XHP-4@JST"
ROW = f"1 |{CELL} 796 шт 5,000 1,00 5,00"


def _answer(reading: ScanReading) -> dict:
    return scan_answer(ScanSources(), "/scan/1", reading)


def _model(monkeypatch) -> dict:
    page = {"kind": "UPD", "number": "5", "lines": [{"seq": 1, "name": "Колодка", "makerArticle": CELL, "qty": 5,
                                                     "unit": "шт"}]}
    return _answer(scan_reading.model_view([page]))


def _pdf_text(monkeypatch) -> dict:
    monkeypatch.setattr(scan_reading, "pdf_text", lambda content: ROW)
    monkeypatch.setattr(scan_reading, "parse_upd_text", lambda text: RecognisedUpd(upd_number="5"))
    return _answer(scan_reading._text_layer(b""))


def _tesseract(monkeypatch) -> dict:
    monkeypatch.setattr(scan_reading, "recognise_upd_text",
                        lambda content, kind: (RecognisedUpd(upd_number="5"), "", ROW))
    return _answer(scan_reading._read_scan(b"", "image/png", None, ()))


def _edo(monkeypatch) -> dict:
    items = (EdoItem(name="Колодка", code=CELL, unit="шт", okei="796", quantity=Decimal(5)),)
    delivery = EdoDelivery(number="5", day=date(2026, 12, 1), supplier="ООО Ромашка", inn="", basis="",
                           prd_number="", prd_date=None, items=items, note="")
    return edo_answer(ScanSources(), "/scan/1", delivery)


def _registry(monkeypatch, *, read_name: str = "Колодка") -> dict:
    document = {"supplier": "ООО Ромашка", "inn": "", "upd_number": "5", "upd_date": None, "basis": "",
                "lines": [{"article": CELL, "name": "Колодка", "quantity": "5", "unit": "шт"}]}
    monkeypatch.setattr(scan_recognition, "upd_document", lambda *args, **kwargs: document)
    reading = ScanReading(RecognisedUpd(upd_number="5", supplier="ООО Ромашка"),
                          (item_line(read_name, Decimal(5), "шт", article=CELL),))
    return _answer(reading)


@pytest.mark.parametrize("path", [_model, _pdf_text, _tesseract, _edo, _registry])
def test_every_path_splits_the_cell_in_the_row_and_in_its_original(monkeypatch, path):
    row, = path(monkeypatch)["lines"]
    assert (row["article"], row["manufacturer"]) == ("XHP-4", "JST")
    assert (row["original"]["article"], row["original"]["manufacturer"]) == ("XHP-4", "JST")
    assert row["maker_printed"] is True


def test_the_mark_survives_the_stored_reading_and_is_absent_without_an_at():
    reading = ScanReading(RecognisedUpd(), (item_line(CELL, Decimal(1), "шт"), item_line("XHP-4", Decimal(1), "шт")))
    stored = scan_reading.reading_json(reading)
    assert stored.count("maker_printed") == 1
    assert [line.maker_printed for line in scan_reading.reading_from_json(stored).lines] == [True, False]


def test_a_registry_row_without_a_matching_scan_row_is_split_in_its_original_too(monkeypatch):
    row, = _registry(monkeypatch, read_name="Другое")["lines"]
    assert row["original"]["learning_eligible"] is False
    assert (row["article"], row["original"]["article"], row["original"]["manufacturer"]) == ("XHP-4", "XHP-4", "JST")
