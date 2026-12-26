"""«Прочитать заново» and scans a restart left without an answer (26.12.2026): one paid reading for two presses, the better
reading stays, a delivery with accepted lots is never touched, a file that kills the process is not read for ever."""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.modules.warehouse import scan_jobs, scan_jobs_api, scan_recognition
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork, WarehouseReceiptFileRow, WarehouseReceiptRow
from app.modules.warehouse.receipt_scan import NO_TEXT, RecognisedUpd
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import ScanReading, reading_from_json, reading_json, why_old_stays
from app.modules.warehouse.upd_lines import UpdLine
from app.shared.clock import shop_ago
from app.shared.doc_reader.transport import Cause
from app.shared.identity import Actor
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
    (_reading(3), _reading(3, "++", header=""), "прочитано меньше, чем было"),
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
    assert why_old_stays(old, new) == stays
    kept = reading_from_json(reading_json(old))  # as it lies in the base
    assert why_old_stays(kept, new) == stays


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
    assert done["reread"] == {"shown": "new", "saved": True, "rows": 2, "rows_before": 0} and len(fake.requests) == 4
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
    said = {"shown": "old", "saved": False, "rows": 0, "rows_before": 2}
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

    _change(sessions, WarehouseReceiptFileRow, this, content_type="application/xml")  # an ЭДО file is read exactly, once
    assert refused()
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


def test_a_delivery_with_accepted_lots_keeps_its_reading_and_its_lists(shop, api):  # noqa: F811
    admin, sessions = shop
    more = {**PAGE_1, "lines": [*PAGE_1["lines"], *PAGE_2["lines"]]}
    api(_reply(PAGE_1), _reply(more), _reply(PAGE_1), _reply(more))
    first = _upload(admin)
    link, kept = first["scan_file"], _file(sessions, first["scan_file"])
    receipt = _delivery(admin, link)
    line = first["result"]["lines"][0]
    _accept(admin, receipt, article=line["article"] or line["name"])
    before = _lists(admin, receipt)
    result = _answer(admin, link)
    assert len(result["lines"]) == 3 and result["note"].startswith(scan_recognition.ACCEPTED), "the answer shows the better one"
    assert result["reread"] == {"shown": "new", "saved": False, "rows": 3, "rows_before": 2}
    assert _file(sessions, link) == kept and _lists(admin, receipt) == before
    # Without an accepted line the delivery takes the better reading.
    other = _upload(admin)
    opened = _delivery(admin, other["scan_file"], upd_number="124")
    assert _answer(admin, other["scan_file"])["reread"]["saved"] is True and _lists(admin, opened)[1]["lines"] == 3


def test_a_line_accepted_while_the_file_is_read_again_counts(shop, api, monkeypatch):  # noqa: F811
    admin, sessions = shop
    more = {**PAGE_1, "lines": [*PAGE_1["lines"], *PAGE_2["lines"]]}
    api(_reply(PAGE_1), _reply(more))
    first = _upload(admin)
    link, kept = first["scan_file"], _file(sessions, first["scan_file"])
    receipt = _delivery(admin, link)
    real = scan_recognition.read_scan

    def slow(*args):
        _accept(admin, receipt)
        return real(*args)

    monkeypatch.setattr(scan_recognition, "read_scan", slow)
    assert _answer(admin, link)["reread"]["saved"] is False and _file(sessions, link) == kept


def test_a_closed_delivery_keeps_its_reading(shop, api):  # noqa: F811
    admin, sessions = shop
    api(500, 500, 500, _reply(PAGE_1))
    first = _upload(admin)
    kept = _file(sessions, first["scan_file"])
    receipt = _delivery(admin, first["scan_file"])
    _change(sessions, WarehouseReceiptRow, WarehouseReceiptRow.id == UUID(receipt["id"]), closed_at=NOW, closed_by="Кладовщик", closed_reason="не привезли")
    assert _answer(admin, first["scan_file"])["reread"]["saved"] is False and _file(sessions, first["scan_file"]) == kept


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
    """(second) → the job picked up at that second of the process, or None."""
    factory = app.state.warehouse_uow_factory

    def at(second: float) -> str | None:
        found = scan_recognition.pick_up_lost(factory, scan_recognition.ScanSources(warehouse=factory), NOW, lambda: second)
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


def test_the_pickup_passes_over_a_delivery_with_accepted_lots_and_one_being_read(shop, api, lost, look, monkeypatch):  # noqa: F811
    admin, sessions = shop
    fake = api(_reply(PAGE_1))
    accepted, busy, free = lost(timedelta(hours=5)), lost(timedelta(hours=4)), lost(timedelta(hours=3))
    receipt = _delivery(admin, accepted["scan_file"])
    _accept(admin, receipt)
    before = _lists(admin, receipt)
    real = scan_recognition.recognition_try_lock

    class Taken:
        __enter__, __exit__ = lambda self: False, lambda self, *error: False

    monkeypatch.setattr(scan_recognition, "recognition_try_lock", lambda uow, job_id: Taken() if str(job_id) == busy["id"] else real(uow, job_id))
    assert look(100.0) == free["id"] and len(fake.requests) == 1
    assert _file(sessions, accepted["scan_file"]) == "" and _lists(admin, receipt) == before and _row(sessions, busy["id"]).attempts == 0


def test_a_line_accepted_while_a_lost_scan_is_read_keeps_the_lists(shop, api, lost, look, monkeypatch):  # noqa: F811
    admin, sessions = shop
    api(_reply(PAGE_1))
    job = lost(timedelta(hours=1))
    receipt = _delivery(admin, job["scan_file"])
    real = scan_recognition.read_scan
    monkeypatch.setattr(scan_recognition, "read_scan", lambda *args: (_accept(admin, receipt), real(*args))[1])
    assert look(100.0) == job["id"] and _file(sessions, job["scan_file"]) == ""
    assert len(_poll(admin, job["id"])["result"]["lines"]) == 2, "the answer stays with the job"


def test_the_agents_poll_is_what_picks_it_up(queue, monkeypatch):  # noqa: F811
    called = []
    monkeypatch.setattr(scan_jobs_api, "pick_up_lost", lambda *args: called.append(args))
    admin, agent, _clock, _sessions = queue
    job = _new_job(admin)  # the agent's PC is known to the server
    assert _claim(agent) == job and len(called) == 1


# --- two processes, and what the base itself refuses -----------------------------------------------------------------------

def _stored(engine, recognition: str) -> UUID:
    file_id, now = uuid4(), NOW
    with engine.begin() as connection:
        connection.execute(WarehouseReceiptFileRow.__table__.insert().values(
            id=file_id, file_name="upd.pdf", content_type="application/pdf", size=3, content=b"%PD", uploaded_by="Агент", uploaded_at=now, recognition=recognition))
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
