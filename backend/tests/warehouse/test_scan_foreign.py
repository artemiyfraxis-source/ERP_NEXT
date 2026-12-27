"""A sheet that is no УПД among the sheets of one (27.12.2026): whatever way the document comes in and wherever the stranger
stands, the answer is a question — its header and rows are of the УПД's own sheets only, the stranger is named."""

from __future__ import annotations

import io
import itertools
import json
from dataclasses import replace

from uuid import UUID, uuid4

import pytest

from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
from app.modules.warehouse.receipt_scan import RecognisedUpd
from app.modules.warehouse.scan_foreign import merge_sheets, set_aside
from app.modules.warehouse.scan_reading import ScanReading, better_reading, merge_readings, model_view, reading_from_json, reading_json
from app.modules.warehouse.upd_lines import item_line
from app.shared.doc_reader import pages as doc_pages
from app.shared.doc_reader import reader
from app.shared.doc_reader.transport import Cause
from app.workflows.receipt_upd_registry import ReceiptFile, scan_document
from tests.identity.test_api_tokens import _csrf, tokens_api  # noqa: F401  (fixture)
from tests.warehouse.test_receipts import HEADER, LINE
from tests.warehouse.test_receipt_llm import KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand  # noqa: F401  (fixtures)

BILL = {"docKind": "OTHER", "number": "СЧ-900", "date": "2026-01-15", "sellerName": "ООО «Чужой»", "sellerInn": "7707083893",
        "basis": "Счет № 900 от 15.01.2026", "paymentDoc": "№ 5 от 01.01.2026", "totalGross": 999, "crossCheckTotal": 999,
        "lines": [{"seq": 1, "article": "Ч-1", "name": "Чужая позиция", "unit": "шт", "qty": 7, "price": 10, "net": 70, "vatRate": "22%",
                   "vat": 15.4, "gross": 85.4}]}
BLANK = {"docKind": "OTHER", "number": None, "lines": []}
FOREIGN = ("900", "Чужой", "7707083893", "Чужая позиция", "Ч-1", "999")
FAILS = 3  # requests a page that is never read costs: the main model twice, the fallback one once
SCAN, MERGE, REREAD, JOBS = (f"/api/stock/receipts/{tail}" for tail in ("scan", "scan-merge", "scan-reread", "scan-jobs/"))
# the sheets of the document: У — the first of the УПД, у — its second, С — a bill, О — an empty page called OTHER, ! — not read
# «!»: every model fails on it, tesseract finds nothing
PLACES = {"first": "СУу", "middle": "УСу", "last": "УуС", "only": "С", "two only": "СС", "with a failed page": "С!", "failed, then УПД": "С!У"}
PAGES = {"У": PAGE_1, "у": PAGE_2, "С": BILL, "О": BLANK, "!": None}


def _clean(answer: dict) -> None:
    """Nothing of the stranger in what a screen could place."""
    lines = [{key: value for key, value in line.items() if key != "file_id"} for line in answer["lines"]]  # a random id may hold «900»
    placed = json.dumps({"lines": lines} | {key: answer[key] for key in ("recognised", "source_supplier")} | {"missing": answer.get("missing", "")}, ensure_ascii=False)
    assert not [word for word in FOREIGN if word in placed], placed


def _own(document: str) -> ScanReading:
    return merge_readings([model_view([PAGES[page]]) for page in document if page in "Уу"] or [ScanReading(RecognisedUpd())])


@pytest.fixture()
def shop(stand):  # noqa: F811
    admin, sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    return admin, sessions


def _pdf(pages: int) -> bytes:
    from pypdf import PdfWriter

    writer, buffer = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    writer.write(buffer)
    return buffer.getvalue()


def _drawn(monkeypatch) -> None:
    """As many page pictures as the PDF has pages."""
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


def _plan(document: str) -> list:
    """The model's answers page by page; for a page it fails on both models are asked."""
    return [answer for page in document for answer in ([_reply(PAGES[page])] if PAGES[page] is not None else [500] * FAILS)]


def _upload(admin, name: str, content: bytes) -> dict:
    job = admin.post(SCAN, headers=_csrf(admin), files={"file": (name, content, "application/pdf")}).json()
    return admin.get(JOBS + job["id"]).json()["result"]


def _glued(admin, files: list[str]) -> dict:
    job = admin.post(MERGE, headers=_csrf(admin), json={"files": files}).json()
    return job["result"] or admin.get(JOBS + job["id"]).json()["result"]


@pytest.mark.parametrize("way", ["together", "sheet by sheet", "one file", "reread of the glued file"])
@pytest.mark.parametrize("place", PLACES)
def test_every_way_in_answers_with_a_question_and_nothing_of_the_stranger(shop, api, monkeypatch, way, place):  # noqa: F811
    admin, _sessions = shop
    _drawn(monkeypatch)
    document = PLACES[place]
    if way in ("sheet by sheet", "reread of the glued file") and len(document) < 2:
        pytest.skip("one sheet is not glued")
    model = api(*_plan(document))
    if way == "one file":
        answers = [_upload(admin, "все.pdf", _pdf(len(document)))]
    else:
        files, answers = [], []
        for number, page in enumerate(document, start=1):
            answer = _upload(admin, f"{number}{'-счёт' if page == 'С' else '-упд'}.pdf", _pdf(1))
            files.append(answer["scan_file"])
            assert ("foreign" in answer) is (page == "С")
            _clean(answer)
            if way == "sheet by sheet" and number > 1:  # every sheet the document so far is glued and answered
                answers.append(_glued(admin, files))
        if way != "sheet by sheet" and len(files) > 1:
            answers.append(_glued(admin, files))
        elif len(files) == 1:
            answers = [answer]
        if way.startswith("reread"):
            model.plan = _plan(document)
            job = admin.post(REREAD, headers=_csrf(admin), json={"file": answers[-1]["scan_file"]}).json()
            answers.append(admin.get(JOBS + job["id"]).json()["result"])
    for count, answer in enumerate(answers, start=2 if way == "sheet by sheet" else len(document)):
        so_far = document[:count]
        _clean(answer)
        assert ("foreign" in answer) is ("С" in so_far)
        if "С" not in so_far:
            continue
        own, foreign = _own(so_far), answer["foreign"]
        assert answer["recognised"]["upd_number"] == own.found.upd_number and [line["upd_name"] for line in answer["lines"]] == [line.name for line in own.lines]
        assert foreign["everything"] is (set(so_far) == {"С"})
        assert ("as_is" in foreign) is foreign["everything"]
        if foreign["everything"]:  # what `main` would have placed, for the press «внести как есть»
            whole = merge_readings([model_view([BILL])] * count)
            assert [line["upd_name"] for line in foreign["as_is"]["lines"]] == [line.name for line in whole.lines]
            assert foreign["as_is"]["recognised"]["upd_number"] == whole.found.upd_number != ""
        assert len(foreign["rows"]) == so_far.count("С") and {row["upd_name"] for row in foreign["rows"]} == {"Чужая позиция"}
        number = document.index("С") + 1
        if way == "one file" and place != "only":
            assert foreign["words"] == ("Документ не похож на УПД" if foreign["everything"] else f"Стр. {number} — не УПД")
        elif len(document) > 1:
            assert f"ист {number} «{number}-счёт.pdf»" in foreign["words"], foreign["words"]
            assert foreign["rows"][0]["sheet"] == f"лист {number} «{number}-счёт.pdf»"


@pytest.mark.parametrize("place", PLACES)
def test_the_own_part_reads_as_if_the_stranger_were_not_there(place):
    document = PLACES[place]
    reading = set_aside(_reading(document))
    own = _own(document)
    aside = reading.aside
    assert aside is not None and aside.everything is (set(document) == {"С"})
    assert (aside.own.found, [line.name for line in aside.own.lines]) == (own.found, [line.name for line in own.lines])
    if "!" not in document and not aside.everything:
        assert (aside.own.note, aside.own.missing, aside.own.checks) == (own.note, own.missing, own.checks)
    assert [line.name for _place, line in aside.rows] == ["Чужая позиция"] * document.count("С")
    kept = reading_from_json(reading_json(reading))
    assert reading_json(kept) == reading_json(reading) and set_aside(kept) is kept


def _reading(document: str) -> ScanReading:
    """One file as the reader leaves it: a page the model failed on is None, its rows are tesseract's."""
    pages = tuple(PAGES[page] for page in document)
    read = model_view(pages)
    if "!" not in document:
        return read
    merged = merge_readings([read, ScanReading(RecognisedUpd(), engine="tesseract")])
    return ScanReading(merged.found, merged.lines, merged.note, pages=pages, causes=(Cause("timeout", "main", document.index("!") + 1),))


def test_a_failed_page_is_not_a_stranger_and_its_rows_stay():
    spare = item_line("Гайка М3", 5, "шт")
    reading = ScanReading(RecognisedUpd(supplier="ООО «Чужой»", inn="7707083893", upd_number="СЧ-900"), (*model_view([BILL]).lines, spare),
                          pages=(BILL, None), causes=(Cause("timeout", "main", 2),))
    aside = set_aside(reading).aside
    assert aside.words == "Стр. 1 — не УПД" and not aside.everything
    assert aside.own.lines == (spare,) and aside.own.found == RecognisedUpd() and aside.own.causes == reading.causes
    assert set_aside(ScanReading(RecognisedUpd(), pages=(None, None))).aside is None


def test_an_empty_page_called_other_changes_nothing_but_alone_it_is_no_upd():
    names = lambda: pytest.fail("no stranger, no names")  # noqa: E731
    for document in ("УО", "УуО", "ОУ", "УОу", "ОУОуО"):  # a flatbed scans every back as a sheet of its own
        reading = model_view([PAGES[page] for page in document])
        assert set_aside(reading) is reading
        sheets = [model_view([PAGES[page]]) for page in document]
        assert reading_json(merge_sheets(sheets, names)) == reading_json(merge_readings(sheets))
        assert [line.name for line in merge_sheets(sheets, names).lines] == [line.name for line in _own(document).lines]
    assert set_aside(model_view([BLANK])).aside.words == "Документ не похож на УПД"
    mixed = merge_sheets([model_view([BLANK]), model_view([PAGE_1]), model_view([BILL])], lambda: [("1.pdf", 1), ("2.pdf", 1), ("3.pdf", 1)])
    assert mixed.aside.words == "Лист 3 «3.pdf» — не УПД", "the back is not named, the bill is"
    backs = merge_sheets([model_view([BLANK]), model_view([BILL])], lambda: [("1.pdf", 1), ("2.pdf", 1)])
    assert backs.aside.everything and backs.aside.words == "Документ не похож на УПД"


def test_two_readings_that_disagree_about_a_sheet_leave_the_question():
    """The first reading called the bill a stranger; read again, the model calls it УПД."""
    names = lambda: [("упд.pdf", 1), ("счёт.pdf", 1)]  # noqa: E731
    before = merge_sheets([model_view([PAGE_1]), model_view([BILL])], names)
    turned = {**BILL, "docKind": "UPD"}
    again = set_aside(model_view([PAGE_1, turned]), before=before.aside)
    assert again.aside.words == "Лист 2 «счёт.pdf»: одно чтение говорит, что это УПД, другое — что нет"
    assert again.aside.own.found == model_view([PAGE_1]).found and [line.name for line in again.aside.own.lines] == [line.name for line in model_view([PAGE_1]).lines]
    assert again.aside.unsure == ("лист 2 «счёт.pdf»",) and [line.name for _place, line in again.aside.rows] == ["Чужая позиция"]
    third = set_aside(model_view([PAGE_1, turned]), before=again.aside)
    assert third.aside == again.aside, "and the next one too"
    # the other way round, a page nobody read this time, a text read in one piece, a document that was no УПД at all
    assert set_aside(model_view([PAGE_1, BILL]), before=None).aside.words == "Стр. 2 — не УПД"
    lost = set_aside(ScanReading(RecognisedUpd(), pages=(PAGE_1, None), causes=(Cause("timeout", "main", 2),)), before=before.aside)
    assert lost.aside is not None and lost.aside.unsure
    piece = set_aside(model_view([{**PAGE_1, "lines": [*PAGE_1["lines"], *BILL["lines"]]}]), before=before.aside)
    assert piece.aside.everything and piece.aside.own.lines == (), "it cannot be told which rows are the bill's"


def test_rows_read_without_a_header_never_take_the_strangers_one():
    old = set_aside(ScanReading(model_view([BILL]).found, (), pages=(BILL, {"docKind": "UPD", "lines": []})))
    assert old.found.upd_number and old.aside.own.found.empty
    new = ScanReading(RecognisedUpd(), (item_line("Гайка", 5, "шт"),))
    assert better_reading(old, new)[0].found.empty
    kept = replace(old, aside=replace(old.aside, own=model_view([PAGE_1])))
    assert better_reading(kept, new)[0].found.upd_number == "А-17"


def test_a_page_that_was_not_drawn_does_not_shift_the_number():
    reading = ScanReading(RecognisedUpd(), pages=(PAGE_1, BILL), causes=(Cause("without_2_of_3", "pictures"),))
    assert set_aside(reading).aside.words == "Стр. 3 — не УПД"


def test_strangers_are_named_by_sheet_and_page():
    letter = model_view([BILL])
    book = model_view([PAGE_1, BILL])
    merged = merge_sheets([letter, book, letter], lambda: [("счёт.pdf", 1), ("упд.pdf", 2), ("", 1)])
    assert merged.aside.words == "Лист 1 «счёт.pdf», лист 2 «упд.pdf», стр. 2 и лист 3 — не УПД"
    assert [place for place, _line in merged.aside.rows] == ["лист 1 «счёт.pdf»", "лист 2 «упд.pdf», стр. 2", "лист 3"]
    assert merged.aside.numbers == (1, 3, 4)
    again = set_aside(model_view([BILL, PAGE_1, BILL, BILL]), before=merged.aside)
    assert again.aside.words == merged.aside.words, "a reread of the glued file names them the same"
    every = merge_sheets([letter, letter], lambda: [("а.pdf", 1), ("б.pdf", 1)])
    assert every.aside.words == "Ни один лист не похож на УПД: лист 1 «а.pdf», лист 2 «б.pdf»" and every.aside.everything


def test_a_document_without_strangers_is_kept_to_the_byte_as_before():
    spare = ScanReading(RecognisedUpd(), (item_line("Гайка", 5, "шт"),))
    sheets = [model_view([PAGE_1]), model_view([PAGE_2]), model_view([PAGE_2, None]), spare, model_view([{"docKind": "", "lines": []}])]
    names = lambda: pytest.fail("the names are asked for only when a stranger is there")  # noqa: E731
    for count in (1, 2, 3):
        for chosen in itertools.permutations(sheets, count):
            assert reading_json(merge_sheets(list(chosen), names)) == reading_json(merge_readings(list(chosen)))
            assert all(set_aside(reading) is reading for reading in chosen)


# --- what counts the rows afterwards: the registry of purchasing, «Продолжить поставку», «Закрыть поставку…» ------------------------

def _deliver(admin, link: str, line: dict) -> dict:
    receipt = admin.post("/api/stock/receipts", headers=_csrf(admin), json={**HEADER, "scan_file": link}).json()
    accepted = admin.post(f"/api/stock/receipts/{receipt['id']}/accept", headers=_csrf(admin), json={**LINE, "acceptance_id": str(uuid4()), **line})
    assert accepted.status_code == 200, accepted.text
    return receipt


@pytest.mark.parametrize("way", ["glued", "one file"])
def test_the_strangers_rows_are_nobodys_after_the_acceptance(shop, api, monkeypatch, way):  # noqa: F811
    admin, sessions = shop
    _drawn(monkeypatch)
    one = {**PAGE_1, "lines": PAGE_1["lines"][:1]}
    api(_reply(one), _reply(BILL))
    if way == "glued":
        answer = _glued(admin, [_upload(admin, "упд.pdf", _pdf(1))["scan_file"], _upload(admin, "счёт.pdf", _pdf(1))["scan_file"]])
    else:
        answer = _upload(admin, "все.pdf", _pdf(2))
    [row] = answer["lines"]
    receipt = _deliver(admin, answer["scan_file"], {"article": row["article"], "name": row["name"], "upd_name": row["upd_name"], "quantity": row["quantity"], "unit": row["unit"]})
    state = admin.get(f"/api/stock/receipts/{receipt['id']}/unaccepted").json()
    assert (state["lines"], state["missing"], state["finished"]) == (1, [], True), "the bill's row is not «не принято»"
    listed = {item["id"]: item["continuable"] for item in admin.get("/api/stock/receipts").json()["receipts"]}
    assert listed[receipt["id"]] is False
    assert admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_remark"] == answer["foreign"]["words"]
    with sessions() as session:
        kept = session.get(WarehouseReceiptFileRow, UUID(answer["scan_file"].rsplit("/", 1)[1])).recognition
    file = ReceiptFile(uuid4(), "УПД.pdf", "application/pdf", kept)
    document = scan_document({"upd_number": "А-17", "supplier": "ООО «Пример Кабель»"}, file, reading_from_json(kept))
    assert [line.name for line in document.lines] == [PAGE_1["lines"][0]["name"]]
    assert not [word for word in ("Чужая", "СЧ-900", "999") if word in json.dumps(document.pages, ensure_ascii=False)]
    # a reading kept before this rule has no `aside`: what is counted of it does not change
    old = json.loads(kept)
    old.pop("aside")
    before = reading_from_json(json.dumps(old))
    assert before.counted is before and len(scan_document({}, file, before).lines) == 2


def test_a_document_of_nothing_else_is_counted_whole():
    """«Внести как есть»: goods came with a waybill — its rows are the delivery's."""
    reading = set_aside(model_view([BILL]))
    assert reading.aside.everything and reading.counted is reading and len(reading.counted.lines) == 1
