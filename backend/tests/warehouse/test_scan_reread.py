"""«Прочитать заново» and scans a restart left without an answer (26.12.2026): one paid reading for two presses, the better
reading stays, a delivery with accepted lots is never touched, a file that kills the process is not read for ever."""

from __future__ import annotations

import inspect
import json
import re
import threading
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.modules.warehouse import scan_jobs, scan_jobs_api, scan_recognition
from app.modules.warehouse.domain import ReceiptConflict
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, StockLotRow, WarehouseReceiptFileRow, WarehouseReceiptRow
from app.modules.warehouse.receipt_scan import NO_TEXT, PARTLY, RecognisedUpd
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import ScanReading, better_reading, reading_from_json, reading_json
from app.modules.warehouse.upd_lines import UpdLine
from app.shared.clock import shop_ago, shop_day, shop_midnight
from app.shared.doc_reader.transport import Cause
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import Base
from app.workflows.receipt_upd_registry import ReceiptFile, scan_document
from tests.identity.test_api_tokens import NOW, _csrf, tokens_api  # noqa: F401  (fixture)
from tests.test_api_workers import two_processes  # noqa: F401  (fixture: SQLite and PostgreSQL)
from tests.warehouse.test_receipt_llm import KEY, PAGE_1, PAGE_2, SETTINGS, _png, _reply, api, stand  # noqa: F401  (fixtures)
from tests.warehouse.test_receipts import HEADER, LINE
from tests.warehouse.test_scan_jobs import _claim, _new_job, queue  # noqa: F401  (fixture)

REREAD, SCAN, JOBS = "/api/stock/receipts/scan-reread", "/api/stock/receipts/scan", "/api/stock/receipts/scan-jobs"
FILES = "/api/stock/receipts/files/"


@pytest.fixture()
def shop(stand, monkeypatch):  # noqa: F811
    admin, sessions = stand
    admin.put(SETTINGS, headers=_csrf(admin), json={"base_url": "https://llm.example.test/v1", "api_key": KEY})
    monkeypatch.setattr(scan_recognition, "_last_look", [0.0])
    return admin, sessions


def _poll(admin, job_id: str) -> dict:
    response = admin.get(f"{JOBS}/{job_id}")
    assert response.status_code == 200, response.text
    return response.json()


def _upload(admin) -> dict:
    response = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")})
    assert response.status_code == 200, response.text
    return _poll(admin, response.json()["id"])


def _again(admin, link: str):
    return admin.post(REREAD, headers=_csrf(admin), json={"file": link})


def _answer(admin, link: str) -> dict:
    response = _again(admin, link)
    assert response.status_code == 200, response.text
    return _poll(admin, response.json()["id"])["result"]


def _file(sessions, link: str) -> str:
    with sessions() as session:
        return session.scalar(select(WarehouseReceiptFileRow.recognition).where(WarehouseReceiptFileRow.id == UUID(link.rsplit("/", 1)[1])))


def _row(sessions, job_id: str) -> ScanJobRow:
    with sessions() as session:
        return session.get(ScanJobRow, UUID(job_id))


def _change(sessions, row, where, **values) -> None:
    with sessions() as session:
        session.execute(update(row).where(where).values(**values))
        session.commit()


@pytest.fixture()
def no_process(monkeypatch):
    """Inside `with no_process():` the process dies before it reads anything."""
    class Dead:
        def __enter__(self):
            self.real = scan_jobs_api.recognise_job
            scan_jobs_api.recognise_job = lambda *args, **more: None

        def __exit__(self, *error):
            scan_jobs_api.recognise_job = self.real

    monkeypatch.setattr(scan_jobs_api, "recognise_job", scan_jobs_api.recognise_job)
    return Dead


# --- which of the two readings stays ---------------------------------------------------------------------------------------

LATE = Cause("timeout", "main", 1)


def _reading(rows: int, pages: str = "", causes=(), header: str = "А-17") -> ScanReading:
    """`pages`: «+» a page the model read, «-» one it did not."""
    return ScanReading(RecognisedUpd(upd_number=header), (UpdLine("A", "A", Decimal(1), "шт", None, ""),) * rows, pages=tuple({} if page == "+" else None for page in pages), causes=tuple(causes))


@pytest.mark.parametrize(("old", "new", "stays"), [
    # A whole reading: only another whole one with as many rows takes its place.
    (_reading(5, "++"), _reading(5, "++"), ""), (_reading(5, "++"), _reading(6, "++"), ""),
    (_reading(12, "++"), _reading(11, "++"), "строк стало меньше: 11, было 12"),
    (_reading(5, "++"), _reading(9, "+-", [LATE]), "время ответа вышло"),
    (_reading(5, "++"), _reading(0, "", [LATE], header=""), "время ответа вышло"),
    # Not whole — an old record without causes is judged by its pages and rows, not by its silence.
    (_reading(9), _reading(5, "++"), ""), (_reading(9, "+-"), _reading(5, "++"), ""),
    (_reading(5), _reading(5, "+-", [LATE]), ""), (_reading(5), _reading(4, "+-", [LATE]), "время ответа вышло"),
    # Nothing was read before: whatever came is better; a header is not given up for nothing.
    (_reading(0, header=""), _reading(1, "", [LATE], header=""), ""), (_reading(0, header=""), _reading(0, "", [LATE], header=""), ""),
    (_reading(0), _reading(0, "", [LATE], header=""), "время ответа вышло"), (_reading(0), _reading(3, "", [LATE], header=""), ""),
    # Rows that may stand on the sheets this reading did not see: fourteen sheets merged, the reread draws ten pages.
    (_reading(20, "+" * 14), _reading(25, "+" * 10, [Cause("first_10_of_14", "pictures")]), "прочитаны первые 10 страниц из 14"),
    (_reading(20), _reading(25, "+" * 10, [Cause("first_10_of_14", "pictures")]), "прочитаны первые 10 страниц из 14"),
    (_reading(20, "+" * 14, [Cause("first_10_of_23", "pictures", 2)]), _reading(25, "+" * 10, [Cause("first_10_of_36", "pictures")]), "прочитаны первые 10 страниц из 36"),
    (_reading(0, header=""), _reading(25, "+" * 10, [Cause("first_10_of_14", "pictures")]), ""),
    # The same pages missing, or fewer of them: nothing is lost with it.
    (_reading(20, "+" * 10, [Cause("first_10_of_14", "pictures")]), _reading(20, "+" * 10, [Cause("first_10_of_14", "pictures")]), ""),
    (_reading(5, "+" * 7, [Cause("first_7_of_9", "pictures")]), _reading(6, "+" * 8, [Cause("without_8_of_9", "pictures")]), ""),
    (_reading(5, "+" * 7, [Cause("first_7_of_9", "pictures")]), _reading(9, "+" * 8, [Cause("without_3_of_9", "pictures")]), "не прочитаны стр. 3 из 9"),
    (_reading(5, "+"), _reading(9, "+", [Cause("text_60000_of_75000", "text")]), "прочитано начало текста: 80 % длинного документа"),
])
def test_the_better_of_two_readings(old, new, stays):
    for kept in (old, reading_from_json(reading_json(old))):  # as it was made, as it lies in the base
        shown, remark = better_reading(kept, new)
        assert (shown is kept) == bool(stays) and shown.lines == (kept if stays else new).lines
        if stays:
            assert remark == f"Прочитать заново лучше не получилось ({stays}) — показано прежнее чтение"


def test_rows_read_without_a_header_keep_the_header_read_before():
    junk, rows = _reading(1), _reading(40, "++", header="")
    shown, remark = better_reading(junk, rows)
    assert len(shown.lines) == 40 and shown.found.upd_number == "А-17" and shown.note == PARTLY and shown.pages == rows.pages
    assert remark == "Строки прочитаны заново, шапка — из прежнего чтения"
    shown, remark = better_reading(_reading(9), _reading(5, "++", header=""))
    assert shown.found.upd_number == "А-17" and remark == (
        "Прочитано заново: строк теперь 5, было 9 — сверьте с документом. Строки прочитаны заново, шапка — из прежнего чтения")
    assert better_reading(_reading(9), _reading(5, "++"))[1] == "Прочитано заново: строк теперь 5, было 9 — сверьте с документом"
    assert better_reading(_reading(5), _reading(5, "++"))[1] == ""
    new = _reading(0, "", [LATE], header="")  # nothing in it to put a header on
    assert better_reading(_reading(0, header=""), new) == (new, "")


# --- the button ------------------------------------------------------------------------------------------------------------

def test_a_failed_reading_is_read_again_on_the_same_file(shop, api):  # noqa: F811
    admin, sessions = shop
    fake = api(500, 500, 500, _reply(PAGE_1))
    first = _upload(admin)
    link = first["scan_file"]
    assert first["result"]["failure"]["reason"] == "сервис распознавания неисправен, код 500" and first["result"]["lines"] == []
    second = _again(admin, link).json()
    assert second["id"] != first["id"] and second["recognising"] is True and second["scan_file"] == link
    done = _poll(admin, second["id"])["result"]
    assert done["recognised"]["upd_number"] == "А-17" and len(done["lines"]) == 2 and "failure" not in done
    assert done["reread"] == {"shown": "new", "rows": 2, "rows_before": 0} and len(fake.requests) == 4
    assert len(json.loads(_file(sessions, link))["lines"]) == 2
    assert _poll(admin, first["id"])["result"] == first["result"], "the first answer stays what it was"
    assert (_row(sessions, first["id"]).reread, _row(sessions, first["id"]).attempts) == (False, 1)
    assert (_row(sessions, second["id"]).reread, _row(sessions, second["id"]).attempts) == (True, 1)


def test_a_worse_second_reading_leaves_the_first_to_the_byte(shop, api, monkeypatch):  # noqa: F811
    admin, sessions = shop
    one_row = {**PAGE_1, "lines": PAGE_1["lines"][:1]}
    api(_reply(PAGE_1), 429, 429, 429, _reply(one_row))
    first = _upload(admin)
    link, kept = first["scan_file"], _file(sessions, first["scan_file"])
    said = {"shown": "old", "rows": 0, "rows_before": 2}
    result = _answer(admin, link)
    assert result["note"].startswith("Прочитать заново лучше не получилось (слишком много запросов, код 429) — показано прежнее чтение. Строки прочитаны")
    assert result["lines"] == first["result"]["lines"] and result["reread"] == said and _file(sessions, link) == kept
    result = _answer(admin, link)  # whole, and a row is gone
    assert "(строк стало меньше: 1, было 2)" in result["note"] and result["reread"] == {**said, "rows": 1}
    assert len(result["lines"]) == 2 and _file(sessions, link) == kept

    def broken(*args):
        raise RuntimeError(f"boom {KEY}")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    result = _answer(admin, link)
    assert "(ошибка сервера при чтении)" in result["note"] and KEY not in json.dumps(result) and _file(sessions, link) == kept


def test_two_presses_are_one_reading_and_a_lost_one_still_reads_anew(shop, api, no_process):  # noqa: F811
    admin, _sessions = shop
    fake = api(500, 500, 500, _reply(PAGE_1))
    link = _upload(admin)["scan_file"]
    with no_process():
        one, two = _again(admin, link).json(), _again(admin, link).json()
    assert one["id"] == two["id"] and one["recognising"] and len(fake.requests) == 3
    assert _poll(admin, one["id"])["recognising"]  # the poll starts it again
    assert _poll(admin, one["id"])["result"]["recognised"]["upd_number"] == "А-17"
    assert len(fake.requests) == 4, "read once, not taken from the failed reading"


def test_the_first_reading_still_going_is_given_back(shop, api, no_process):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    with no_process():
        first = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
        assert _again(admin, first["scan_file"]).json()["id"] == first["id"]
        # The same scan from the scanner, asked for by another person: only that person may poll it.
        with sessions() as session:
            session.execute(text("PRAGMA foreign_keys = OFF"))
            session.execute(update(ScanJobRow).where(ScanJobRow.id == UUID(first["id"])).values(target_machine_id="pc", requester_id=uuid4()))
            session.commit()
        busy = _again(admin, first["scan_file"])
        assert busy.status_code == 409 and busy.json()["detail"] == scan_recognition.BEING_READ
        _change(sessions, ScanJobRow, ScanJobRow.id == UUID(first["id"]), finished_at=shop_ago(NOW, timedelta(minutes=11)))
        lost = _again(admin, first["scan_file"]).json()
    assert lost["id"] != first["id"], "nobody reads it any more"
    assert _poll(admin, lost["id"])["recognising"] and _poll(admin, lost["id"])["result"]["recognised"]["upd_number"] == "А-17"


def test_what_is_no_upd_scan_is_refused(shop, api):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1), _reply(PAGE_1))
    assert _again(admin, FILES + str(uuid4())).status_code == 404 and _again(admin, "https://example.test/1").status_code == 404
    first = _upload(admin)
    link, this = first["scan_file"], WarehouseReceiptFileRow.id == UUID(first["scan_file"].rsplit("/", 1)[1])
    assert admin.post(REREAD, json={"file": link}).status_code == 403, "no CSRF, no reading"

    def refused() -> bool:
        response = _again(admin, link)
        assert response.status_code in (200, 422), response.text
        return response.status_code == 422 and response.json()["detail"] == scan_recognition.NOT_A_SCAN

    # An ЭДО file is read exactly, once — also when its delivery is continued: the delivery says so, the refusal says why.
    receipt = _delivery(admin, link, upd_number="ЭДО-1")
    assert admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_edo"] is False
    for kind in ("application/xml", "application/zip"):
        _change(sessions, WarehouseReceiptFileRow, this, content_type=kind)
        edo = _again(admin, link)
        assert (edo.status_code, edo.json()["detail"]) == (422, scan_recognition.EDO_EXACT)
        assert admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_edo"] is True
    _change(sessions, WarehouseReceiptRow, WarehouseReceiptRow.id == UUID(receipt["id"]), scan_file="")
    assert admin.get(f"/api/stock/receipts/{receipt['id']}").json()["receipt"]["scan_edo"] is False
    _change(sessions, WarehouseReceiptFileRow, this, content_type="image/png")
    # After 30 days the jobs are gone: a plain scan of the МФУ card looks the same, unless the file was read or a delivery has it.
    with sessions() as session:
        session.execute(ScanJobRow.__table__.delete())
        session.commit()
    kept = _file(sessions, link)
    _change(sessions, WarehouseReceiptFileRow, this, recognition="")
    assert refused()
    _change(sessions, WarehouseReceiptFileRow, this, recognition=kept)
    assert not refused()
    with sessions() as session:
        session.execute(ScanJobRow.__table__.delete())
        session.commit()
    _change(sessions, WarehouseReceiptFileRow, this, recognition="")
    _delivery(admin, link)
    assert not refused()


def test_a_plain_scan_of_the_mfu_card_is_refused_while_its_job_is_there(shop, api):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    first = _upload(admin)
    with sessions() as session:
        session.execute(text("PRAGMA foreign_keys = OFF"))
        session.execute(update(ScanJobRow).values(purpose="plain", result="", attempts=0, capture_settings={"color": "gray"}, target_machine_id="pc", target_scanner="s"))
        session.commit()
    assert _again(admin, first["scan_file"]).status_code == 422


# --- who may read again ------------------------------------------------------------------------------------------------

RECEIVING = "/api/receiving/upd"


@pytest.mark.parametrize(("sections", "warehouse", "receiving", "scanner"), [
    ({"warehouse": "edit"}, True, False, False), ({"warehouse": "edit", "scan": "edit"}, True, False, True),
    ({"receiving": "edit"}, False, True, False), ({"receiving": "edit", "scan": "edit"}, False, True, True),
    ({"warehouse": "view", "receiving": "view"}, False, False, False), ({"scan": "edit"}, False, False, True),
    ({"warehouse": "view", "receiving": "view", "scan": "edit"}, False, False, True), ({}, False, False, False),
], ids=lambda value: "+".join(f"{key}:{mode}" for key, mode in value.items()) or "nothing" if isinstance(value, dict) else None)
def test_whoever_enters_the_delivery_by_hand_reads_its_scan_again_and_gets_the_answer(shop, api, sections, warehouse, receiving, scanner):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1), _reply(PAGE_1), _reply(PAGE_1))
    link = _upload(admin)["scan_file"]
    scanned = scan_jobs.create_job(SqlAlchemyWarehouseUnitOfWork(sessions), requested_by="Другой", requester_id=uuid4(), now=NOW, target="pc", scanner="s").id
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=uuid4(), name="Кладовщик", department="Склад"), email="w@example.test", roles=frozenset({"employee"}), permissions=sections)
    try:
        by_hand = admin.post("/api/stock/receipts", headers=_csrf(admin), json=HEADER).status_code
        for base, allowed in (("/api/stock/receipts", warehouse), (RECEIVING, receiving)):
            again = admin.post(f"{base}/scan-reread", headers=_csrf(admin), json={"file": link})
            assert again.status_code == (200 if allowed else 403), (base, again.text)
            if allowed:  # the press is worth nothing without the answer
                polled = admin.get(f"{base}/scan-jobs/{again.json()['id']}")
                assert polled.status_code == 200 and polled.json()["result"]["reread"]["shown"], polled.text
            if warehouse and base != RECEIVING or receiving and base == RECEIVING or scanner and base != RECEIVING:
                assert admin.get(f"{base}/scan-jobs/{scanned}").status_code == (404 if scanner else 403), "a scanner's job is scanning"
        assert (by_hand == 200) is warehouse
    finally:
        del app.dependency_overrides[authenticated_principal]


# --- a delivery that has accepted lots -------------------------------------------------------------------------------------

def _delivery(admin, link: str, **header) -> dict:
    response = admin.post("/api/stock/receipts", headers=_csrf(admin), json={**HEADER, "scan_file": link, **header})
    assert response.status_code == 200, response.text
    return response.json()


def _accept(admin, receipt: dict, **line) -> None:
    response = admin.post(f"/api/stock/receipts/{receipt['id']}/accept", headers=_csrf(admin), json={**LINE, "acceptance_id": str(uuid4()), **line})
    assert response.status_code == 200, response.text


def _lists(admin, receipt: dict) -> tuple:
    rows = {row["id"]: row["continuable"] for row in admin.get("/api/stock/receipts").json()["receipts"]}
    return rows[receipt["id"]], admin.get(f"/api/stock/receipts/{receipt['id']}/unaccepted").json()


# What each way of reading does to the delivery in each state: SAVED — its reading is the new one; ALONE — nothing of it moves,
# the answer stays with the job and says so; SKIPPED — not even read.
SAVED, ALONE, SKIPPED = "saved", "left alone", "skipped"
STATES = ("no receipt", "open", "with lots", "closed")
OUTCOMES = {
    "first in time": (SAVED, SAVED, SAVED, SAVED),
    "first but late": (SAVED, SAVED, ALONE, ALONE),
    "reread of an answered job": (SAVED, SAVED, ALONE, ALONE),
    "reread while the first job waits, in time": (SAVED, SAVED, SAVED, SAVED),  # that job itself is answered
    "reread while the first job waits, late": (SAVED, SAVED, ALONE, ALONE),
    "pickup": (SAVED, SAVED, SKIPPED, SKIPPED),
    "open window's poll, in time": (SAVED, SAVED, SAVED, SAVED),
    "open window's poll, late": (SAVED, SAVED, ALONE, ALONE),
}


@pytest.mark.parametrize(("way", "state", "outcome"), [(way, state, outcome) for way, row in OUTCOMES.items() for state, outcome in zip(STATES, row)])
def test_what_a_reading_does_to_its_delivery(shop, api, no_process, look, way, state, outcome):  # noqa: F811
    admin, sessions = shop
    if way == "reread of an answered job":
        fake = api(500, 500, 500, _reply(PAGE_1))
        job = _upload(admin)
    else:
        fake = api(_reply(PAGE_1))
        with no_process():
            job = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
    age = {"pickup": timedelta(hours=1)}.get(way, timedelta(minutes=11 if "late" in way else 9))
    _change(sessions, ScanJobRow, ScanJobRow.id == UUID(job["id"]), finished_at=shop_ago(NOW, age))
    link, asked = job["scan_file"], len(fake.requests)
    kept = _file(sessions, link)
    receipt = None if state == "no receipt" else _delivery(admin, link)
    if state == "with lots":
        _accept(admin, receipt)
    if state == "closed":
        _change(sessions, WarehouseReceiptRow, WarehouseReceiptRow.id == UUID(receipt["id"]), closed_at=NOW, closed_by="Кладовщик", closed_reason="не привезли")
    before = _lists(admin, receipt) if receipt else None

    if way.startswith("first"):
        factory = app.state.warehouse_uow_factory
        assert scan_recognition.recognise_job(factory, scan_recognition.ScanSources(warehouse=factory), scan_jobs.get_job(factory(), UUID(job["id"]), now=NOW), None, NOW)
    elif way.startswith("open window's poll"):
        _poll(admin, job["id"])
    elif way == "pickup":
        assert look(100.0) == (None if outcome == SKIPPED else job["id"])
    else:
        again = _again(admin, link).json()
        assert (again["id"] == job["id"]) == ("first job waits" in way)
        job = again

    if outcome == SAVED:
        assert len(json.loads(_file(sessions, link))["lines"]) == 2
        assert receipt is None or _lists(admin, receipt)[1]["lines"] == 2
    else:
        assert _file(sessions, link) == kept and _lists(admin, receipt) == before
    if outcome == SKIPPED:
        assert len(fake.requests) == asked, "nobody waits for it: not paid for"
        return
    result = _poll(admin, job["id"])["result"]
    assert len(result["lines"]) == 2 and len(fake.requests) == asked + 1, "the answer is there in any case"
    assert result.get("settled", False) == (outcome == ALONE) == result["note"].startswith(scan_recognition.SETTLED)


def test_an_ordinary_upload_is_kept_though_a_line_was_accepted_by_hand_meanwhile(shop, api, monkeypatch):  # noqa: F811
    """As before 0281: the window waits for the reading, «Реестр УПД» takes its rows from it."""
    admin, sessions = shop
    api(_reply(PAGE_1))
    real, made = scan_recognition.read_scan, []

    def slow(*args):
        with sessions() as session:
            link = FILES + str(session.scalar(select(WarehouseReceiptFileRow.id)))
        made.append(_delivery(admin, link))
        _accept(admin, made[0])
        return real(*args)

    monkeypatch.setattr(scan_recognition, "read_scan", slow)
    result = _upload(admin)["result"]
    assert len(result["lines"]) == 2 and not {"settled", "reread"} & set(result) and result["note"].startswith("Строки прочитаны со скана")
    assert _lists(admin, made[0])[1]["lines"] == 2
    reading = reading_from_json(_file(sessions, result["scan_file"]))
    registry = scan_document({"supplier": "ООО Бета", "upd_number": "А-17"}, ReceiptFile(uuid4(), "1.pdf", "application/pdf", ""), reading)
    assert len(registry.lines) == 2


@pytest.mark.parametrize("accepted", [True, False])
def test_a_sheet_read_for_a_merge_does_not_move_its_own_delivery(shop, api, monkeypatch, accepted):  # noqa: F811
    """Sheet 1 failed, its delivery was typed by hand, then sheet 2 is added: the new job is in time, sheet 1 is not."""
    admin, sessions = shop
    real = scan_recognition.read_scan

    def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(scan_recognition, "read_scan", broken)
    first = _upload(admin)
    assert first["result"]["note"] == scan_recognition.FAILED and _file(sessions, first["scan_file"]) == ""
    receipt = _delivery(admin, first["scan_file"])
    if accepted:
        _accept(admin, receipt)
    before = _lists(admin, receipt)
    monkeypatch.setattr(scan_recognition, "read_scan", real)
    fake = api(_reply(PAGE_2), _reply(PAGE_1))
    second = _upload(admin)
    response = admin.post("/api/stock/receipts/scan-merge", headers=_csrf(admin), json={"files": [first["scan_file"], second["scan_file"]]})
    assert response.status_code == 200, response.text
    merged = _poll(admin, response.json()["id"])
    assert len(merged["result"]["lines"]) == 3 and "settled" not in merged["result"] and len(fake.requests) == 2
    assert len(json.loads(_file(sessions, merged["scan_file"]))["lines"]) == 3
    if accepted:
        assert _lists(admin, receipt) == before and _file(sessions, first["scan_file"]) == ""
    else:
        assert _lists(admin, receipt)[1]["lines"] == 2


def test_twelve_lines_accepted_by_hand_and_the_first_job_read_after_all(shop, api, no_process):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    with no_process():  # the server was restarted
        first = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
    receipt = _delivery(admin, first["scan_file"])
    for number in range(12):
        _accept(admin, receipt, article=f"CON-{number:03d}")
    _change(sessions, ScanJobRow, ScanJobRow.id == UUID(first["id"]), finished_at=shop_ago(NOW, timedelta(minutes=11)))
    before = _lists(admin, receipt)
    again = _again(admin, first["scan_file"]).json()
    assert again["id"] == first["id"] and len(_poll(admin, again["id"])["result"]["lines"]) == 2
    assert _lists(admin, receipt) == before and _file(sessions, first["scan_file"]) == ""


@pytest.mark.parametrize("answered", [True, False])
def test_a_line_accepted_while_a_reread_or_a_late_job_reads_counts(shop, api, monkeypatch, no_process, answered):  # noqa: F811
    admin, sessions = shop
    more = {**PAGE_1, "lines": [*PAGE_1["lines"], *PAGE_2["lines"]]}
    if answered:
        api(_reply(PAGE_1), _reply(more))
        job = _upload(admin)
    else:
        api(_reply(more))
        with no_process():
            job = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
        _change(sessions, ScanJobRow, ScanJobRow.id == UUID(job["id"]), finished_at=shop_ago(NOW, timedelta(minutes=11)))
    link, kept = job["scan_file"], _file(sessions, job["scan_file"])
    receipt = _delivery(admin, link)
    real, lists = scan_recognition.read_scan, []

    def slow(*args):
        _accept(admin, receipt)
        lists.append(_lists(admin, receipt))
        return real(*args)

    monkeypatch.setattr(scan_recognition, "read_scan", slow)
    result = _answer(admin, link)
    assert result["settled"] is True and len(result["lines"]) == 3 and _file(sessions, link) == kept and lists == [_lists(admin, receipt)]


def test_the_kept_reading_has_one_writer():
    """`keep_recognition` is the raw write of `warehouse_receipt_files.recognition`: only `keep_reading` may call it, after it
    looked at the delivery and at the reading kept before."""
    root = Path(scan_recognition.__file__).parents[2]
    sources = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8") for path in root.rglob("*.py")}
    calls = [(name, line.strip()) for name, text_ in sources.items() for line in text_.splitlines() if "keep_recognition(" in line and "def " not in line]
    assert calls == [("modules/warehouse/scan_recognition.py", "uow.receipts.keep_recognition(file_id, reading_json(shown))")]
    body = inspect.getsource(scan_recognition.keep_reading)
    assert calls[0][1] in body and body.index("_settled(") < body.index("keep_recognition(")
    writes = [name for name, text_ in sources.items() for _ in re.findall(r"\brecognition=|\.recognition = |SET recognition", text_)]
    assert writes == ["modules/warehouse/infrastructure.py"], "no other statement writes the column"


def test_a_press_while_the_answer_is_put_together_starts_nothing(shop, api, monkeypatch):  # noqa: F811
    admin, sessions = shop
    fake = api(_reply(PAGE_1))
    real, pressed = scan_recognition.scan_answer, []

    def pressing(sources, link, reading):
        assert _file(sessions, link), "kept already, not answered yet"
        pressed.append(_again(admin, link).json()["id"])
        return real(sources, link, reading)

    monkeypatch.setattr(scan_recognition, "scan_answer", pressing)
    first = _upload(admin)
    with sessions() as session:
        assert pressed == [first["id"]] and session.scalars(select(ScanJobRow.id)).all() == [UUID(first["id"])] and len(fake.requests) == 1


# --- a job without an answer -----------------------------------------------------------------------------------------------

@pytest.fixture()
def lost(shop, no_process):
    """(age) → the id of a job whose process died."""
    admin, sessions = shop

    def make(age: timedelta) -> dict:
        with no_process():
            job = admin.post(SCAN, headers=_csrf(admin), files={"file": ("1.png", _png(), "image/png")}).json()
        _change(sessions, ScanJobRow, ScanJobRow.id == UUID(job["id"]), finished_at=shop_ago(NOW, age))
        return job

    return make


@pytest.fixture()
def look():
    """(second, now) → the job picked up at that second of the process, or None."""
    factory = app.state.warehouse_uow_factory

    def at(second: float, now=NOW) -> str | None:
        found = scan_recognition.pick_up_lost(factory, scan_recognition.ScanSources(warehouse=factory), now, lambda: second)
        return str(found) if found else None

    return at


def test_lost_jobs_are_read_once_the_oldest_first(shop, api, lost, look):  # noqa: F811
    _admin, sessions = shop
    fake = api(*[_reply(PAGE_1)] * 3)
    lost(timedelta(minutes=5))  # may still be read
    lost(timedelta(days=8))  # nobody's any more
    assert look(100.0) is None
    second, first = lost(timedelta(minutes=30)), lost(timedelta(hours=3))
    assert look(130.0) is None, "one look a minute"
    assert look(161.0) == first["id"] and look(222.0) == second["id"] and look(300.0) is None and len(fake.requests) == 2
    assert json.loads(_row(sessions, first["id"]).result)["recognised"]["upd_number"] == "А-17"


def test_a_file_the_process_dies_on_is_started_twice_and_answered(shop, api, lost, look, monkeypatch):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    bad, good = lost(timedelta(hours=3)), lost(timedelta(minutes=30))

    class Killed(BaseException):
        """No `except Exception` hears it, nothing after it runs: the process is gone."""

    real, starts = scan_recognition.read_scan, []

    def deadly(*args):
        starts.append(_row(sessions, bad["id"]).attempts)
        raise Killed

    monkeypatch.setattr(scan_recognition, "read_scan", deadly)
    for second in (100.0, 200.0):
        with pytest.raises(Killed):
            look(second)
    monkeypatch.setattr(scan_recognition, "read_scan", real)
    assert starts == [1, 2], "marked before the reading"
    assert look(300.0) == bad["id"] and look(400.0) == good["id"]
    answer = _poll(admin, bad["id"])["result"]
    assert answer["note"] == scan_recognition.FAILED and answer["failure"]["causes"][0]["code"] == "crashed"
    assert _file(sessions, bad["scan_file"]) == "" and "failure" not in _poll(admin, good["id"])["result"]
    # The screen's poll counts too: it does not pay for a third reading either.
    third = lost(timedelta(minutes=1))
    _change(sessions, ScanJobRow, ScanJobRow.id == UUID(third["id"]), attempts=2)
    monkeypatch.setattr(scan_recognition, "read_scan", deadly)
    _poll(admin, third["id"])
    assert _poll(admin, third["id"])["result"]["note"] == scan_recognition.FAILED


def test_a_reread_that_dies_twice_shows_the_old_reading(shop, api, no_process):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    first = _upload(admin)
    with no_process():
        again = _again(admin, first["scan_file"]).json()
    _change(sessions, ScanJobRow, ScanJobRow.id == UUID(again["id"]), attempts=2)
    _poll(admin, again["id"])
    result = _poll(admin, again["id"])["result"]
    assert result["lines"] == first["result"]["lines"] and "(ошибка сервера при чтении)" in result["note"] and "failure" not in result


def test_the_pickup_passes_over_a_file_being_read(shop, api, lost, look):  # noqa: F811
    _admin, sessions = shop
    fake = api(_reply(PAGE_1))
    busy, free = lost(timedelta(hours=4)), lost(timedelta(hours=3))
    with scan_jobs.recognition_try_lock(app.state.warehouse_uow_factory(), UUID(busy["scan_file"].rsplit("/", 1)[1])) as got:
        assert got and look(100.0) == free["id"] and len(fake.requests) == 1
    assert _row(sessions, busy["id"]).attempts == 0 and _row(sessions, busy["id"]).picked_up_at is None


def test_the_pickup_has_a_ceiling_for_a_day(shop, api, lost, look, monkeypatch):  # noqa: F811
    _admin, sessions = shop
    fake = api(*[_reply(PAGE_1)] * 9)
    monkeypatch.setattr(scan_recognition, "PICKUPS_A_DAY", 2)
    jobs = [lost(timedelta(hours=hours)) for hours in (9, 8, 7, 6)]
    kept = lost(timedelta(hours=12))  # read, and the process died before the answer: nothing to pay for
    _change(sessions, WarehouseReceiptFileRow, WarehouseReceiptFileRow.id == UUID(kept["scan_file"].rsplit("/", 1)[1]),
            recognition=reading_json(ScanReading(RecognisedUpd(upd_number="А-17"))))
    assert [look(second) for second in (100.0, 200.0, 300.0, 400.0, 500.0)] == [kept["id"], jobs[0]["id"], jobs[1]["id"], None, None]
    assert len(fake.requests) == 2 and _row(sessions, kept["id"]).picked_up_at is None
    # A new process knows the count too; the next shop day has a ceiling of its own.
    monkeypatch.setattr(scan_recognition, "_last_look", [0.0])
    assert look(1.0) is None and look(100.0, shop_midnight(shop_day(NOW) + timedelta(days=1)) + timedelta(minutes=1)) == jobs[2]["id"]
    assert scan_recognition.PICKUPS_A_DAY == 2 and len(fake.requests) == 3


def test_the_agents_poll_is_what_picks_it_up(queue, monkeypatch):  # noqa: F811
    called = []
    monkeypatch.setattr(scan_jobs_api, "pick_up_lost", lambda *args: called.append(args))
    admin, agent, _clock, _sessions = queue
    job = _new_job(admin)  # the agent's PC is known to the server
    assert _claim(agent) == job and len(called) == 1


# --- two processes, and what the base itself refuses -----------------------------------------------------------------------

def _stored(engine, recognition: str, answered: bool = True) -> UUID:
    file_id, now = uuid4(), NOW
    with engine.begin() as connection:
        connection.execute(WarehouseReceiptFileRow.__table__.insert().values(
            id=file_id, file_name="upd.pdf", content_type="application/pdf", size=3, content=b"%PD", uploaded_by="Агент", uploaded_at=now, recognition=recognition))
        if answered:
            connection.execute(ScanJobRow.__table__.insert().values(
                id=uuid4(), status="done", requested_by="Кладовщик", created_at=now, claimed_at=now, finished_at=now, file_id=file_id, error="", result="{}"))
    return file_id


def _factories(engines) -> list:
    return [(lambda sessions=sessionmaker(bind=engine, expire_on_commit=False): SqlAlchemyWarehouseUnitOfWork(sessions)) for engine in engines]


def test_two_processes_asking_at_once_queue_one_reading(two_processes):  # noqa: F811
    kept = reading_json(ScanReading(RecognisedUpd(), note=NO_TEXT, causes=(LATE,)))
    file_id, factories = _stored(two_processes[0], kept), _factories(two_processes)
    start, jobs = threading.Barrier(2, timeout=10), []

    def press(index: int) -> None:
        start.wait()
        jobs.append(scan_recognition.reread(factories[index](), file_id, Actor(id=uuid4(), name="Кладовщик", department="Склад"), NOW).id)

    threads = [threading.Thread(target=press, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(15)
    assert len(jobs) == 2 and jobs[0] == jobs[1]
    with two_processes[0].connect() as connection:
        assert connection.execute(select(ScanJobRow.id).where(ScanJobRow.file_id == file_id, ScanJobRow.result == "")).scalars().all() == [jobs[0]]
        assert connection.execute(select(WarehouseReceiptFileRow.recognition)).scalar_one() == kept, "the press itself changes no reading"


PERSON = Actor(id=uuid4(), name="Петрова", department="Склад")


@pytest.fixture()
def readers(two_processes, monkeypatch):  # noqa: F811
    """Two API processes over one base, and a paid reading that lasts until it is let go."""
    engines = two_processes
    needed, queue_ = set(), [WarehouseReceiptRow.__table__, StockLotRow.__table__]
    while queue_:
        table = queue_.pop()
        if table not in needed:
            needed.add(table)
            queue_ += [key.column.table for key in table.foreign_keys]
    Base.metadata.create_all(engines[0], tables=list(needed))
    monkeypatch.setattr(scan_recognition, "_last_look", [0.0])
    monkeypatch.setattr(scan_recognition, "scan_answer", lambda _sources, link, reading: {"scan_file": link, "lines": [1] * len(reading.lines), "note": ""})

    class Readers:
        def __init__(self):
            self.factories, self.calls = _factories(engines), []
            self.started, self.go, self.found = threading.Event(), threading.Event(), {}

        def read(self, _factory, file_id, _config):
            self.calls.append(file_id)
            self.started.set()
            assert self.go.wait(20)
            return _reading(2, "+")

        def lost(self, minutes: int, foreign: bool = False) -> tuple[UUID, UUID]:
            """(job, file) of a scan nobody answered."""
            file_id = _stored(engines[0], "", answered=False)
            job_id, then = uuid4(), shop_ago(NOW, timedelta(minutes=minutes))
            with engines[0].begin() as connection:
                if foreign:
                    connection.execute(ScanAgentRow.__table__.insert().values(machine_id="pc", pc_name="ПК", first_seen=then, last_seen=then))
                connection.execute(ScanJobRow.__table__.insert().values(
                    id=job_id, status="done", requested_by="Иванов", created_at=then, claimed_at=then, finished_at=then, file_id=file_id, error="", result="",
                    **({"target_machine_id": "pc", "target_scanner": "s", "requester_id": uuid4()} if foreign else {})))
            return job_id, file_id

        def job(self, job_id: UUID):
            return scan_jobs.get_job(self.factories[1](), job_id, now=NOW)

        def recognise(self, process: int, job_id: UUID) -> bool:
            return scan_recognition.recognise_job(self.factories[process], scan_recognition.ScanSources(), self.job(job_id), None, NOW)

        def pick_up(self, process: int, second: float) -> UUID | None:
            return scan_recognition.pick_up_lost(self.factories[process], scan_recognition.ScanSources(), NOW, lambda: second)

        def apart(self, name: str, action) -> threading.Thread:
            thread = threading.Thread(target=lambda: self.found.__setitem__(name, action()))
            thread.start()
            return thread

    made = Readers()
    monkeypatch.setattr(scan_recognition, "_read_file", made.read)
    yield made
    made.go.set()


def test_a_pickup_does_not_read_what_a_reread_is_reading(readers):
    """Иванов's scanner job waits for 11 minutes, Петрова pressed «Прочитать заново», then an agent's poll comes."""
    ivanov, file_id = readers.lost(11, foreign=True)
    hers = scan_recognition.reread(readers.factories[0](), file_id, PERSON, NOW)
    assert hers.id != ivanov and hers.reread
    reading = readers.apart("hers", lambda: readers.recognise(0, hers.id))
    assert readers.started.wait(20)
    assert readers.pick_up(1, 100.0) is None and readers.calls == [file_id], "the file is being read"
    readers.go.set()
    reading.join(20)
    assert readers.found == {"hers": True} and len(json.loads(readers.job(hers.id).result)["lines"]) == 2
    assert readers.pick_up(1, 200.0) == ivanov and readers.calls == [file_id], "answered from the reading kept meanwhile"
    assert len(json.loads(readers.job(ivanov).result)["lines"]) == 2


def test_a_reread_does_not_read_what_a_pickup_is_reading(readers):
    ivanov, file_id = readers.lost(11, foreign=True)
    reading = readers.apart("picked", lambda: readers.pick_up(0, 100.0))
    assert readers.started.wait(20)
    with pytest.raises(ReceiptConflict, match="сейчас читается"):
        scan_recognition.reread(readers.factories[1](), file_id, PERSON, NOW)
    readers.go.set()
    reading.join(20)
    assert readers.found == {"picked": ivanov} and readers.calls == [file_id]


def test_a_second_reread_while_the_first_reads_is_the_same_one(readers):
    first, file_id = readers.lost(1)
    assert scan_recognition.reread(readers.factories[0](), file_id, PERSON, NOW).id == first
    readers.go.set()
    assert readers.recognise(0, first) and readers.calls == [file_id]
    readers.go.clear()
    readers.started.clear()
    again = scan_recognition.reread(readers.factories[0](), file_id, PERSON, NOW)
    reading = readers.apart("again", lambda: readers.recognise(0, again.id))
    assert readers.started.wait(20)
    other = Actor(id=uuid4(), name="Сидоров", department="Склад")
    assert scan_recognition.reread(readers.factories[1](), file_id, other, NOW).id == again.id
    assert readers.recognise(1, again.id) is False, "the other window's poll leaves"
    readers.go.set()
    reading.join(20)
    assert readers.found == {"again": True} and readers.calls == [file_id] * 2


def test_two_processes_pick_up_one_at_a_time(readers):
    older, first_file = readers.lost(60)
    newer, second_file = readers.lost(30)
    reading = readers.apart("one", lambda: readers.pick_up(0, 100.0))
    assert readers.started.wait(20)
    assert readers.pick_up(1, 200.0) is None and readers.calls == [first_file], "nor another file: one paid reading in the whole ERP"
    readers.go.set()
    reading.join(20)
    assert readers.found == {"one": older} and readers.pick_up(1, 300.0) == newer and readers.calls == [first_file, second_file]
    assert scan_jobs.pickups_since(readers.factories[0](), NOW) == 2


def test_a_merge_waits_for_its_sheet_and_does_not_pay_twice(readers):
    sheet, file_id = readers.lost(1)
    reading = readers.apart("sheet", lambda: readers.recognise(0, sheet))
    assert readers.started.wait(20)
    merge = readers.apart("merge", lambda: scan_recognition.sheet_reading(readers.factories[1], file_id, lambda: None))
    merge.join(0.5)
    assert merge.is_alive() and readers.calls == [file_id]
    readers.go.set()
    reading.join(20)
    merge.join(20)
    assert len(readers.found["merge"].lines) == 2 and readers.calls == [file_id]


def test_the_base_holds_one_waiting_reread_and_two_attempts(two_processes):  # noqa: F811
    engine, _other = two_processes
    file_id = _stored(engine, "")
    uow = _factories([engine])[0]

    def add(**values) -> UUID:
        job_id, now = uuid4(), NOW
        with engine.begin() as connection:
            connection.execute(ScanJobRow.__table__.insert().values(**{
                "id": job_id, "status": "done", "requested_by": "К", "created_at": now, "claimed_at": now, "finished_at": now,
                "file_id": file_id, "error": "", "result": "", "reread": True, **values}))
        return job_id

    waiting = add()
    with pytest.raises(IntegrityError):
        add()
    add(reread=False)
    assert [scan_jobs.start_attempt(uow(), waiting) for _ in range(4)] == [True, True, False, False]
    with pytest.raises(IntegrityError):
        add(attempts=3, reread=False)
    scan_jobs.save_result(uow(), waiting, "{}")
    assert not scan_jobs.start_attempt(uow(), waiting) and add(), "answered: the next press is a new job"
    open_job = {"status": "pending", "claimed_at": None, "finished_at": None, "file_id": None}
    for broken in ({"attempts": 1, "reread": False}, {"reread": True}):
        with pytest.raises(IntegrityError):
            add(**open_job, **broken)
    add(**open_job, reread=False)
    assert scan_jobs.ATTEMPTS_MAX == 2, "frozen in the CHECK of 0281"
