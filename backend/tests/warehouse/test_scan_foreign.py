"""A sheet that is no УПД among the sheets of one (27.12.2026): the reading and the answer are what they would be without this
rule — a question is added beside them, whatever way the document comes in and wherever the stranger stands."""

from __future__ import annotations

import io
import itertools
import json
from uuid import UUID, uuid4

import pytest

from app.modules.warehouse import scan_recognition
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, StockLotRow, WarehouseReceiptFileRow
from app.modules.warehouse.scan_foreign import _marks, merged_question
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import merge_readings, model_view, reading_from_json, reading_json
from app.shared.doc_reader import pages as doc_pages
from app.shared.doc_reader import reader
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401  (fixture)
from tests.warehouse.test_receipt_llm import KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand  # noqa: F401  (fixtures)
from tests.warehouse.test_receipts import HEADER, LINE

BILL = {"docKind": "OTHER", "number": "СЧ-900", "date": "2026-01-15", "sellerName": "ООО «Чужой»", "sellerInn": "7707083893",
        "basis": "Счет № 900 от 15.01.2026", "paymentDoc": "№ 5 от 01.01.2026", "totalGross": 999, "crossCheckTotal": 999,
        "lines": [{"seq": 1, "article": "Ч-1", "name": "Чужая позиция", "unit": "шт", "qty": 7, "price": 10, "net": 70, "vatRate": "22%",
                   "vat": 15.4, "gross": 85.4}]}
BLANK = {"docKind": "OTHER", "number": None, "lines": []}
FAILS = 3  # requests a page that is never read costs: the main model twice, the fallback one once
SCAN, MERGE, REREAD, JOBS = (f"/api/stock/receipts/{tail}" for tail in ("scan", "scan-merge", "scan-reread", "scan-jobs/"))
# the sheets of the document: У — the first of the УПД, у — its second, С — a bill, О — an empty page called OTHER, ! — every
# model fails on it
PLACES = {"first": "СУу", "middle": "УСу", "last": "УуС", "only": "С", "two only": "СС", "with a failed page": "С!", "failed, then УПД": "С!У",
          "with backs": "УОСО"}
CLEAN = ("У", "Уу", "УО", "ОУ", "УОуО", "О", "У!")
PAGES = {"У": PAGE_1, "у": PAGE_2, "С": BILL, "О": BLANK, "!": None}
WAYS = ["together", "sheet by sheet", "one file", "reread of the glued file"]


@pytest.fixture()
def shop(stand, monkeypatch):  # noqa: F811
    admin, sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})

    def draw(content, folder):
        from pypdf import PdfReader

        paths = []
        for number, _page in enumerate(PdfReader(io.BytesIO(content)).pages, start=1):
            path = folder / f"page-{number}.png"
            path.write_bytes(_png())
            paths.append(path)
        return paths
    monkeypatch.setattr(doc_pages, "_pdf_pages", draw)
    # the pages are asked for in parallel; the made-up model answers in the order it is asked
    pool = reader.ThreadPoolExecutor
    monkeypatch.setattr(reader, "ThreadPoolExecutor", lambda *_args, **_more: pool(1))
    return admin, sessions


def _pdf(pages: int) -> bytes:
    from pypdf import PdfWriter

    writer, buffer = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    writer.write(buffer)
    return buffer.getvalue()


def _plan(document: str) -> list:
    return [answer for page in document for answer in ([_reply(PAGES[page])] if PAGES[page] is not None else [500] * FAILS)]


def _upload(admin, name: str, content: bytes) -> dict:
    job = admin.post(SCAN, headers=_csrf(admin), files={"file": (name, content, "application/pdf")}).json()
    return admin.get(JOBS + job["id"]).json()["result"]


def _glued(admin, files: list[str]) -> dict:
    job = admin.post(MERGE, headers=_csrf(admin), json={"files": files}).json()
    return job["result"] or admin.get(JOBS + job["id"]).json()["result"]


def _again(admin, link: str) -> dict:
    job = admin.post(REREAD, headers=_csrf(admin), json={"file": link}).json()
    return admin.get(JOBS + job["id"]).json()["result"]


def _as_main(sessions, answer: dict) -> dict:
    """The answer without the question is the one of the reading kept with the file: nothing of the rule is in either."""
    with sessions() as session:
        kept = session.get(WarehouseReceiptFileRow, UUID(answer["scan_file"].rsplit("/", 1)[1])).recognition
    plain = scan_recognition.scan_answer(scan_recognition.ScanSources(warehouse=lambda: SqlAlchemyWarehouseUnitOfWork(sessions)), answer["scan_file"], reading_from_json(kept))
    extra = ("foreign", "reread", "note")
    assert {key: value for key, value in answer.items() if key not in extra} == {key: value for key, value in plain.items() if key not in extra}
    assert answer["note"].endswith(plain["note"]) and "foreign" not in kept
    return answer


def _come_in(shop, model, document: str, way: str) -> list[tuple[str, dict]]:
    """[(the sheets so far, the answer)] of the document coming in this way; every answer is `main`'s."""
    admin, sessions = shop
    model.plan = _plan(document)
    if way == "one file":
        return [(document, _as_main(sessions, _upload(admin, "все.pdf", _pdf(len(document)))))]
    single = [_as_main(sessions, _upload(admin, f"{number}{'-счёт' if page == 'С' else '-упд'}.pdf", _pdf(1))) for number, page in enumerate(document, start=1)]
    answers, files = list(zip(document, single)), [answer["scan_file"] for answer in single]
    if way == "sheet by sheet":
        return answers[:1] + [(document[:count], _as_main(sessions, _glued(admin, files[:count]))) for count in range(2, len(document) + 1)]
    if len(files) < 2:
        return answers
    glued = [*answers, (document, _as_main(sessions, _glued(admin, files)))]
    if way.startswith("reread"):
        model.plan = _plan(document)
        glued.append((document, _as_main(sessions, _again(admin, glued[-1][1]["scan_file"]))))
    return glued


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("place", PLACES)
def test_every_way_in_adds_a_question_and_changes_nothing_else(shop, api, way, place):  # noqa: F811
    document = PLACES[place]
    for so_far, answer in _come_in(shop, api(), document, way):
        assert ("foreign" in answer) is ("С" in so_far), so_far
        if "С" not in so_far:
            continue
        question, at = answer["foreign"], document.index("С") + 1
        rows = [answer["lines"][index]["upd_name"] for index, _place in question["marks"]]
        assert set(rows) == {"Чужая позиция"} and len(rows) == sum(line["upd_name"] == "Чужая позиция" for line in answer["lines"])
        if set(so_far) == {"С"}:
            assert question["words"] == "Документ не похож на УПД"
        elif way == "one file":
            assert question["words"] == f"Стр. {at} — не УПД" and question["marks"][0][1] == f"стр. {at}"
        else:
            assert question["words"] == f"Лист {at} «{at}-счёт.pdf» — не УПД" and question["marks"][0][1] == f"лист {at} «{at}-счёт.pdf»"


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("document", CLEAN)
def test_a_document_without_a_stranger_is_answered_as_ever(shop, api, way, document):  # noqa: F811
    """All УПД, with blank backs, with a page nobody read: no question, the same bytes."""
    for _so_far, answer in _come_in(shop, api(), document, way):
        assert "foreign" not in answer


def test_the_kept_reading_of_a_glued_document_is_the_plain_merge(shop, api):  # noqa: F811
    _admin, sessions = shop
    for document in ("СУ", "УС", "Уу"):
        [*_single, (_all, answer)] = _come_in(shop, api(), document, "together")
        with sessions() as session:
            kept = session.get(WarehouseReceiptFileRow, UUID(answer["scan_file"].rsplit("/", 1)[1])).recognition
        assert json.loads(kept)["pages"] == json.loads(reading_json(merge_readings([model_view([PAGES[page]]) for page in document])))["pages"]
        assert "foreign" not in kept and "aside" not in kept


def test_a_question_once_asked_stays_when_another_reading_sees_no_stranger(shop, api):  # noqa: F811
    """The model calls the bill УПД the second time; or the whole document is read as one text."""
    admin, sessions = shop
    model = api()
    [*_single, (_all, first)] = _come_in(shop, model, "УС", "together")
    for second in ([PAGE_1, {**BILL, "docKind": "UPD"}], [PAGE_1, PAGE_2]):
        model.plan = [_reply(page) for page in second]
        again = _again(admin, first["scan_file"])
        _as_main(sessions, again)
        assert again["foreign"]["words"] == "Лист 2 «2-счёт.pdf» — не УПД (так при прошлом чтении)", "said once, not twice"
        assert [again["lines"][index]["upd_name"] for index, _place in again["foreign"]["marks"]] == [
            line["upd_name"] for line in again["lines"] if line["upd_name"] == "Чужая позиция"]
    receipt = admin.post("/api/stock/receipts", headers=_csrf(admin), json={**HEADER, "scan_file": first["scan_file"]}).json()
    remark = lambda: admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_remark"]  # noqa: E731
    assert remark().startswith("Лист 2 «2-счёт.pdf» — не УПД")
    with sessions() as session:  # the jobs are purged after 30 days: the reading still says it, by the page
        session.execute(ScanJobRow.__table__.delete())
        session.commit()
    assert remark() == ""  # and that reading, the last one, calls every page УПД


def test_a_row_of_the_bill_is_accepted_from_the_question_to_the_lot(shop, api):  # noqa: F811
    """«Внести всё» → «Проверить правило» → «Принять»: the server finds the source row of every line it answered with."""
    admin, sessions = shop
    for number, (document, way) in enumerate([("СУ", "together"), ("С", "one file"), ("УС", "one file"), ("УС", "reread of the glued file")]):
        _so_far, answer = _come_in(shop, api(), document, way)[-1]
        assert answer["foreign"]
        upd = {**HEADER, "scan_file": answer["scan_file"], "upd_number": f"В-{number}", "supplier": answer["recognised"]["supplier"],
               "supplier_inn": answer["recognised"]["inn"]}
        receipt = admin.post("/api/stock/receipts", headers=_csrf(admin), json=upd).json()
        with sessions() as session:
            before = session.query(StockLotRow).count()
        for line in answer["lines"]:
            learning = {"file_id": line["file_id"], "source_line_key": line["source_line_key"], "action": "none", "confirm_supplier_name": False,
                        "pack_size": "", "quantity_basis": "base", "convert_quantity": False}
            preview = admin.post("/api/stock/receipts/learning-preview", headers=_csrf(admin), json={
                "file_id": line["file_id"], "source_line_key": line["source_line_key"], "supplier": upd["supplier"], "supplier_inn": upd["supplier_inn"], "confirm_supplier_name": False})
            assert preview.status_code == 200, preview.text
            accepted = admin.post(f"/api/stock/receipts/{receipt['id']}/accept", headers=_csrf(admin), json={
                **LINE, "acceptance_id": str(uuid4()), "article": line["article"] or line["upd_name"], "name": line["name"], "upd_name": line["upd_name"],
                "quantity": line["quantity"], "unit": line["unit"], "learning": learning})
            assert accepted.status_code == 200, accepted.text
        with sessions() as session:
            assert session.query(StockLotRow).count() == before + len(answer["lines"])
        assert admin.get(f"/api/stock/receipts/{receipt['id']}/unaccepted").json()["finished"] is True


def test_the_marks_follow_the_order_of_the_document():
    line = lambda name: {"upd_name": name}  # noqa: E731
    bill = "лист 2"
    # the same item on both sheets, both rows kept: the second one is the bill's
    assert _marks([line("гайка"), line("гайка")], [("гайка", ""), ("гайка", bill)]) == [[1, bill]]
    # the merge dropped the repeat: the row is the УПД's as well
    assert _marks([line("гайка")], [("гайка", ""), ("гайка", bill)]) == []
    assert _marks([line("гайка"), line("болт")], [("гайка", bill), ("гайка", ""), ("болт", "")]) == []
    # rows of a page no model read stand between
    assert _marks([line("x"), line("болт"), line("y"), line("винт")], [("болт", bill), ("винт", "")]) == [[1, bill]]
    # the registry of purchasing stands in for the reading: nothing of the bill is there
    assert _marks([line("шайба")], [("болт", bill)]) == []


def test_strangers_are_named_by_sheet_and_page():
    bill, book = model_view([BILL]), model_view([PAGE_1, BILL])
    merged = merge_readings([bill, book, bill])
    answer = {"lines": [{"upd_name": line.name} for line in merged.lines]}
    question = merged_question([bill, book, bill], [("счёт.pdf", 1), ("упд.pdf", 2), ("", 1)], answer)
    assert question["words"] == "Лист 1 «счёт.pdf», лист 2 «упд.pdf», стр. 2 и лист 3 — не УПД"
    for sheets in itertools.permutations([model_view([PAGE_1]), model_view([PAGE_2]), model_view([BLANK])]):
        assert merged_question(sheets, [("", 1)] * 3, {"lines": []}) is None
