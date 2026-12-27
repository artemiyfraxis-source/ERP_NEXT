"""A sheet that is no УПД among the sheets of one (27.12.2026): the reading and the answer are what they would be without this
rule — a question is added beside them, whatever way the document comes in and wherever the stranger stands."""

from __future__ import annotations

import io
import itertools
import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from app.modules.warehouse import scan_jobs, scan_recognition
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, StockLotRow, WarehouseReceiptFileRow
from app.modules.warehouse.scan_foreign import _marks, marker, question
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import merge_readings, model_view, reading_from_json, reading_json
from app.shared.clock import shop_ago, shop_now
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
OLD = shop_ago(shop_now(), timedelta(days=60))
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
        rows = again["lines"]
        assert [index for index, _place in again["foreign"]["marks"]] == list(range(len(model_view([PAGE_1]).lines), len(rows))), "all of that sheet"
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


def test_strangers_are_named_by_sheet_and_page(shop, api):  # noqa: F811
    admin, sessions = shop
    model = api()
    model.plan = _plan("СУСС")
    files = [_upload(admin, name, _pdf(count))["scan_file"] for name, count in (("счёт.pdf", 1), ("упд.pdf", 2), ("письмо.pdf", 1))]
    glued = _glued(admin, files)
    assert glued["foreign"]["words"] == "Лист 1 «счёт.pdf», лист 2 «упд.pdf», стр. 2 и лист 3 «письмо.pdf» — не УПД"
    assert set(glued["foreign"]) == {"words", "marks"}, "what the server keeps for itself is not sent"
    assert _glued(admin, [glued["scan_file"], files[1]])["foreign"]["words"] == (
        "Лист 1 «УПД.pdf», стр. 1, лист 1 «УПД.pdf», стр. 3, лист 1 «УПД.pdf», стр. 4 и лист 2 «упд.pdf», стр. 2 — не УПД")
    with sessions() as session:  # one text of a bill of two pages: the whole sheet
        two = [(UUID(files[1].rsplit("/", 1)[1]), 2)]
        asked, _kept = question(session, uuid4(), {"lines": [{"upd_name": "Чужая позиция"}]}, [model_view([BILL])], two)
        assert asked == {"words": "Документ не похож на УПД", "marks": [[0, "лист 1 «упд.pdf»"]]}


SAID_UPD = {**BILL, "docKind": "UPD"}


def _sequence(shop, model, start: str, steps, before=lambda at: None) -> tuple[list[str], list[tuple[str, dict]]]:
    """The document's sheets after `start` and the steps, and the answer of every step, as the windows ask for them: a reread of
    what stands in the document, a page glued to its sheets, a new scan in its place. Every reading from now on calls the bill УПД."""
    admin, sessions = shop
    said = {**PAGES, "С": SAID_UPD}
    read = lambda document: [_reply(said[page]) for page in document]  # noqa: E731
    first = _come_in(shop, model, start, "together")
    sheets, current, document = [answer["scan_file"] for _so_far, answer in first[:len(start)]], first[-1][1], start
    answers = []
    for at, step in enumerate(steps):
        before(at)
        if step == "reread":
            model.plan = read(document)
            current = _again(admin, current["scan_file"])
        elif step == "page":
            model.plan = read("у")
            sheets, document = [*sheets, _upload(admin, "ещё.pdf", _pdf(1))["scan_file"]], document + "у"
            current = _glued(admin, sheets)
        else:  # «Сканировать заново»: other files, the model looks at the same bill for the first time
            again = _come_in(shop, model, start, "together")
            sheets, current, document = [answer["scan_file"] for _so_far, answer in again[:len(start)]], again[-1][1], start
        answers.append((step, _as_main(sessions, current)))
    return sheets, answers


@pytest.mark.parametrize("start", ["С", "УС", "СУ"])
@pytest.mark.parametrize("steps", [steps for count in (1, 2, 3) for steps in itertools.product(("reread", "page", "scan"), repeat=count)], ids="-".join)
def test_no_order_of_the_actions_takes_the_question_back(shop, api, start, steps):  # noqa: F811
    admin, _sessions = shop
    _sheets, answers = _sequence(shop, api(), start, steps)
    for step, answer in answers:
        assert answer.get("foreign"), step
        marked = {answer["lines"][index]["upd_name"] for index, _place in answer["foreign"]["marks"]}
        assert marked == {"Чужая позиция"}, "the rows of the bill and no other"
    receipt = admin.post("/api/stock/receipts", headers=_csrf(admin), json={**HEADER, "scan_file": answers[-1][1]["scan_file"]}).json()
    assert "УПД" in admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_remark"]


def test_a_bill_read_again_as_upd_and_glued_with_a_page_still_asks(shop, api):  # noqa: F811
    _sheets, answers = _sequence(shop, api(), "С", ["reread", "page"])
    assert [answer["foreign"]["words"] for _step, answer in answers] == [
        "Документ не похож на УПД (так при прошлом чтении)", "Лист 1 «1-счёт.pdf» — не УПД (так при прошлом чтении)"]


def test_a_sheet_first_called_a_stranger_in_the_glued_file_is_one_in_the_next_glue(shop, api):  # noqa: F811
    """Each sheet was УПД by itself; a reread of the whole saw the bill; the next page is glued to the sheets, not to the whole."""
    admin, sessions = shop
    model = api()
    model.plan = [_reply(PAGE_1), _reply(SAID_UPD), _reply(PAGE_2)]
    one, two, three = (_upload(admin, name, _pdf(1)) for name in ("1.pdf", "2.pdf", "3.pdf"))
    glued = _glued(admin, [one["scan_file"], two["scan_file"]])
    assert not any("foreign" in answer for answer in (one, two, three, glued))
    model.plan = [_reply(PAGE_1), _reply(BILL)]
    assert _again(admin, glued["scan_file"])["foreign"]["words"] == "Лист 2 «2.pdf» — не УПД"
    files = [answer["scan_file"] for answer in (one, two, three)]
    for sheets, words in ((files, "Лист 2 «2.pdf» — не УПД (так при прошлом чтении)"), (files[1:], "Лист 1 «2.pdf» — не УПД (так при прошлом чтении)"),
                          ([files[2], glued["scan_file"]], "Лист 2 «УПД.pdf», стр. 2 — не УПД")):
        assert _as_main(sessions, _glued(admin, sheets))["foreign"]["words"] == words
    assert "foreign" not in _glued(admin, [files[0], files[2]]), "the sheet is not in this document"


def test_a_new_reading_that_was_not_taken_asks_too(shop, api):  # noqa: F811
    """The old reading stays as the better one; the new one, thrown away, saw a bill."""
    admin, _sessions = shop
    model = api()
    model.plan = _plan("У")
    first = _upload(admin, "1.pdf", _pdf(1))
    model.plan = [_reply({**BILL, "lines": []})]
    again = _again(admin, first["scan_file"])
    assert again["reread"]["shown"] == "old" and again["lines"] and again["foreign"]["words"] == "Документ не похож на УПД"


def _a_month_later(sessions) -> None:
    """Every job so far is 60 days old, and an agent asks for work: the purge."""
    with sessions() as session:
        session.execute(ScanJobRow.__table__.update().values(created_at=OLD, claimed_at=OLD, finished_at=OLD))
        session.commit()
    scan_jobs.claim(SqlAlchemyWarehouseUnitOfWork(sessions), now=shop_now(), machine_id="pc")


def test_the_purge_leaves_a_marker_of_a_question_and_nothing_of_the_document(shop, api):  # noqa: F811
    admin, sessions = shop
    model = api()
    [*_single, (_all, glued)] = _come_in(shop, model, "УС", "together")
    learning = {key: glued["lines"][0][key] for key in ("file_id", "source_line_key")}
    _a_month_later(sessions)
    with sessions() as session:
        left = {str(job.file_id): job.result for job in session.query(ScanJobRow).all()}
    assert len(left) == 2, "the bill and the glued file; the УПД by itself is gone"
    for result in left.values():
        assert set(json.loads(result)) == {"document", "lines", "recognised"} and len(result) < 600
        assert json.loads(result)["lines"] == [] and json.loads(result)["recognised"] == {}
        text = result.casefold()
        assert not any(said.casefold() in text for page in (BILL, PAGE_1) for said in (
            page["number"], page["sellerName"], page["sellerInn"], *(row["name"] for row in page["lines"]), *(row["article"] for row in page["lines"])))
    _a_month_later(sessions)  # the next purges leave a marker as it is
    with sessions() as session:
        assert {str(job.file_id): job.result for job in session.query(ScanJobRow).all()} == left
    # whoever looks for a row in every answer of the file finds none, as after the purge of any other job
    gone = admin.post("/api/stock/receipts/learning-preview", headers=_csrf(admin), json={
        **learning, "supplier": "ООО", "supplier_inn": "", "confirm_supplier_name": True})
    assert gone.status_code == 422 and "распознайте файл заново" in gone.text


def test_a_row_that_reads_strange_is_purged_as_any_other(shop, api):  # noqa: F811
    """The purge runs at every poll of an agent: an answer it took for a question would stop the scanners."""
    admin, sessions = shop
    model = api()
    model.plan = [_reply({**PAGE_1, "lines": [{**PAGE_1["lines"][0], "article": "strange", "name": "strange"}]})]
    assert _upload(admin, "1.pdf", _pdf(1))["lines"][0]["upd_name"] == "strange"
    _a_month_later(sessions)
    with sessions() as session:
        assert session.query(ScanJobRow).count() == 0


@pytest.mark.parametrize("start", ["С", "УС", "СУ"])
@pytest.mark.parametrize("purged", [(0,), (1,), (0, 1, 2)], ids=["after the question", "after the reread", "every time"])
def test_the_question_outlives_the_purge(shop, api, start, purged):  # noqa: F811
    """The bill, a month, read again as УПД, a month, «+ Страница»: still asked, the same words and marks as without the months."""
    _admin, sessions = shop
    steps = ["reread", "page", "reread"]
    plain = [answer["foreign"] for _step, answer in _sequence(shop, api(), start, steps)[1]]
    aged = _sequence(shop, api(), start, steps, before=lambda at: _a_month_later(sessions) if at in purged else None)[1]
    assert [answer["foreign"] for _step, answer in aged] == plain


def test_a_marker_tells_the_rows_of_the_bill_in_one_text_as_the_whole_answer_did(shop, api):  # noqa: F811
    """A file of two pages, the second a bill; then read as one text: which row is whose is known by the names only."""
    admin, sessions = shop
    model = api()
    link = _come_in(shop, model, "УС", "one file")[-1][1]["scan_file"]
    file_id, one_text = UUID(link.rsplit("/", 1)[1]), model_view([{**PAGE_1, "lines": [*PAGE_1["lines"], *BILL["lines"]]}])
    answer = {"lines": [{"upd_name": line.name} for line in one_text.lines]}

    def asked():
        with sessions() as session:
            return question(session, file_id, answer, [one_text])
    whole, kept = asked()
    assert [index for index, _place in whole["marks"]] == [len(answer["lines"]) - 1]
    _a_month_later(sessions)
    assert asked()[0] == whole
    twice = marker(json.dumps({"document": asked()[1]}))  # an answer that took its names from a marker, purged in its turn
    assert json.loads(twice)["document"]["strange"] == json.loads(marker(json.dumps({"document": kept})))["document"]["strange"]


def test_a_delivery_that_took_its_rows_does_not_notice_the_purge(shop, api):  # noqa: F811
    admin, sessions = shop
    _so_far, answer = _come_in(shop, api(), "УС", "together")[-1]
    receipt = admin.post("/api/stock/receipts", headers=_csrf(admin), json={**HEADER, "scan_file": answer["scan_file"]}).json()
    for line in answer["lines"][1:]:
        accepted = admin.post(f"/api/stock/receipts/{receipt['id']}/accept", headers=_csrf(admin), json={
            **LINE, "acceptance_id": str(uuid4()), "article": line["article"] or line["upd_name"], "name": line["name"],
            "upd_name": line["upd_name"], "quantity": line["quantity"], "unit": line["unit"]})
        assert accepted.status_code == 200, accepted.text
    look = lambda: [admin.get(f"/api/stock/receipts/{receipt['id']}{tail}").json() for tail in ("", "/unaccepted")]  # noqa: E731
    before = look()
    assert before[0]["receipt"]["scan_remark"] and before[1]["finished"] is False
    _a_month_later(sessions)
    assert look() == before
