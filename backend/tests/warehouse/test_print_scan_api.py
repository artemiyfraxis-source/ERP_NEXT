"""«Принтеры склада» in «Оборудование» (owner 20.11.2026): the МФУ card scans plainly (never read as a УПД, never in the
УПД lists) and prints PDFs through the agent of its PC; the label printer card lists the TSC queue. Migration 0214."""

import base64
import hashlib
import io
from datetime import timedelta
from uuid import UUID, uuid4

import warnings

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from PIL import Image
from sqlalchemy import select

from app.main import app
from app.modules.warehouse import receipt_ocr, scan_jobs_api
from app.modules.warehouse.devices import DeviceRow, PrinterRow
from app.modules.warehouse.document_print import LEASE, NO_ANSWER, DocumentPrintJobRow
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.workflows.warehouse_stations import model_of, stations
from tests.identity.test_api_tokens import _bearer, _csrf, _issue, _login, tokens_api  # noqa: F401  (fixture)

PC = "mfp-pc"
SCANNER = "{6BDD1FC6-810F-11D0-BEC7-08002BE2092F}\\0001"
MFP = "Pantum BM2300 Series"
HEARTBEAT = "/api/stock/scan/agent/heartbeat"
SCAN_CLAIM = "/api/stock/scan/agent/claim"
DOC_CLAIM = "/api/stock/documents/agent/claim"
CARD = f"/api/stock/devices/mfp/{PC}"


def _pdf(pages: int = 1) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture()
def stand(tokens_api, monkeypatch):  # noqa: F811
    sessions, clock = tokens_api
    monkeypatch.setattr(receipt_ocr, "ocr_text", lambda content, kind: "")
    read: list = []
    monkeypatch.setattr(scan_jobs_api, "recognise_job", lambda *args, **kwargs: read.append(args))
    admin = _login("admin")
    agent = _bearer(_issue(admin, scopes=("labels:print", "scan:upload"), name="Агент склада")["token"])
    agent["X-Agent-Machine-Id"] = PC
    beat(agent)
    return admin, agent, clock, sessions, read


def beat(agent: dict, printers: list[dict] | None = None, version: str = "2.12.0") -> None:
    response = TestClient(app).post(HEARTBEAT, headers=agent, json={
        "machine_id": PC, "pc_name": "DESKTOP-F40DLD9", "version": version,
        "scanners": [{"id": SCANNER, "name": "Pantum BM2300 Series Scanner"}],
        "printers": printers if printers is not None else [
            {"name": "TSC MB341", "kind": "tspl", "driver": "TSC MB341", "port": "USB001"},
            {"name": MFP, "kind": "document", "driver": "Pantum BM2300 Series", "port": "USB002"},
        ],
    })
    assert response.status_code == 200, response.text


def _scan(admin: TestClient, **fields) -> dict:
    response = admin.post(f"{CARD}/scan", headers=_csrf(admin), json={"scanner": SCANNER, **fields})
    assert response.status_code == 200, response.text
    return response.json()


def _claim_scan(agent: dict) -> dict | None:
    response = TestClient(app).post(SCAN_CLAIM, headers=agent, json={"machine_id": PC, "kinds": ["scan", "vna"]})
    assert response.status_code == 200, response.text
    return response.json()["job"]


def _send_scan(agent: dict, job_id: str, content: bytes):
    return TestClient(app).post(f"/api/stock/scan/agent/jobs/{job_id}/result", headers=agent,
                                files={"file": ("scan.pdf", content, "application/pdf")})


def _print(admin: TestClient, content: bytes, copies: int = 1, printer: str = MFP, name: str = "Паспорт.pdf"):
    return admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": printer, "copies": copies},
                      files={"file": (name, content, "application/pdf")})


def _claim_doc(agent: dict, printers=(MFP,)) -> dict | None:
    response = TestClient(app).post(DOC_CLAIM, headers=agent, json={"machine_id": PC, "printers": list(printers)})
    assert response.status_code == 200, response.text
    return response.json()["job"]


def _report(agent: dict, job: dict, outcome: str = "spooled", message: str = ""):
    return TestClient(app).post(f"/api/stock/documents/agent/jobs/{job['id']}/result", headers=agent,
                                json={"machine_id": PC, "attempt": job["attempt"], "outcome": outcome, "message": message})


# --- plain scans ------------------------------------------------------------------------------------------------


def test_a_plain_scan_carries_its_options_is_never_read_and_never_reaches_the_upd_lists(stand):
    admin, agent, clock, sessions, read = stand
    job = _scan(admin, color="color", dpi=600)
    assert (job["status"], job["color"], job["dpi"], job["file"]) == ("pending", "color", 600, "")
    claimed = _claim_scan(agent)
    assert claimed["id"] == job["id"] and claimed["target_scanner"] == SCANNER
    assert claimed["settings"] == {"color": "color", "dpi": 600}, "the agent scans with what the person chose"

    clock.now += timedelta(seconds=5)
    sent = _send_scan(agent, job["id"], _pdf())
    assert sent.status_code == 200, sent.text
    done = admin.get(f"/api/stock/devices/scans/{job['id']}").json()
    assert (done["status"], done["pages"], done["by"]) == ("done", 1, "Admin")
    served = admin.get(done["file"])
    assert served.status_code == 200 and served.content.startswith(b"%PDF-")
    assert read == [], "a plain scan is never sent to the model"
    with sessions() as session:
        row = session.get(ScanJobRow, UUID(job["id"]))
        assert (row.purpose, row.result) == ("plain", "")
    assert admin.get(f"/api/stock/receipts/scan-jobs/{job['id']}").status_code == 404, "not a УПД job"
    assert admin.delete(f"/api/stock/receipts/scan-jobs/{job['id']}", headers=_csrf(admin)).status_code == 404
    card = admin.get(CARD).json()
    assert [scan["id"] for scan in card["scans"]] == [job["id"]]
    assert card["online"] and card["printers"] == [{"name": MFP, "driver": "Pantum BM2300 Series", "present": True}]


def test_the_next_sheet_joins_the_scan_it_continues_into_one_pdf(stand):
    admin, agent, _clock, _sessions, _read = stand
    first = _scan(admin)
    # Одна кнопка (02.12.2026): без полей — цветной скан в наибольшем разрешении (до 600 dpi).
    assert _claim_scan(agent)["settings"] == {"color": "color", "dpi": 600}
    assert _send_scan(agent, first["id"], _pdf(2)).status_code == 200
    second = _scan(admin, append_to=first["id"])
    _claim_scan(agent)
    assert _send_scan(agent, second["id"], _pdf()).status_code == 200
    joined = admin.get(f"/api/stock/devices/scans/{second['id']}").json()
    assert joined["pages"] == 3 and joined["append_to"] == first["id"]
    assert len(PdfReader(io.BytesIO(admin.get(joined["file"]).content)).pages) == 3
    assert [scan["id"] for scan in admin.get(CARD).json()["scans"]] == [second["id"]], "the shorter PDF is folded in"


def test_a_scan_needs_a_live_scanner_of_that_pc_and_the_scan_right(stand):
    admin, agent, clock, _sessions, _read = stand
    refused = admin.post(f"{CARD}/scan", headers=_csrf(admin), json={"scanner": "другой", "color": "gray", "dpi": 300})
    assert refused.status_code == 422 and "не на связи" in refused.json()["detail"]
    assert admin.post(f"{CARD}/scan", headers=_csrf(admin), json={"scanner": SCANNER, "dpi": 1200}).status_code == 422
    stranger = admin.post(f"{CARD}/scan", headers=_csrf(admin), json={"scanner": SCANNER, "append_to": str(uuid4())})
    assert stranger.status_code == 422 and "не найден" in stranger.json()["detail"]
    operator = _login("operator")
    assert operator.get(CARD).status_code == 403
    assert operator.post(f"{CARD}/scan", headers=_csrf(operator), json={"scanner": SCANNER}).status_code == 403
    clock.now += timedelta(minutes=30)
    late = admin.post(f"{CARD}/scan", headers=_csrf(admin), json={"scanner": SCANNER})
    assert late.status_code == 422, "the PC has not reported for half an hour"


def test_a_plain_scan_over_the_limit_fails_at_once(stand, monkeypatch):
    admin, agent, _clock, _sessions, _read = stand
    from app.modules.warehouse import plain_scans

    monkeypatch.setattr(plain_scans, "SCAN_FILE_LIMIT", 300)
    job = _scan(admin)
    _claim_scan(agent)
    assert _send_scan(agent, job["id"], _pdf(3)).status_code == 422
    failed = admin.get(f"/api/stock/devices/scans/{job['id']}").json()
    assert failed["status"] == "failed" and "20 МБ" in failed["error"]


# --- document printing ------------------------------------------------------------------------------------------


def test_a_pdf_goes_to_the_mfp_once_and_the_agent_reports_it(stand):
    admin, agent, _clock, sessions, _read = stand
    content = _pdf(2)
    queued = _print(admin, content, copies=3)
    assert queued.status_code == 200, queued.text
    job = queued.json()
    assert (job["status"], job["pages"], job["copies"], job["title"], job["printer"]) == ("pending", 2, 3, "Паспорт.pdf", MFP)
    assert _claim_doc(agent, printers=("Другой принтер",)) is None, "only the job's own queue takes it"
    taken = _claim_doc(agent)
    assert taken["id"] == job["id"] and taken["copies"] == 3 and taken["pages"] == 2
    assert base64.b64decode(taken["pdf_b64"]) == content and taken["sha256"] == hashlib.sha256(content).hexdigest()
    assert _claim_doc(agent) is None, "a taken job is never handed out again"
    assert admin.get(f"/api/stock/devices/prints/{job['id']}").json()["status"] == "taken"

    stale = _report(agent, {**taken, "attempt": str(uuid4())})
    assert stale.status_code == 409
    assert _report(agent, taken).json() == {"ok": True, "status": "spooled"}
    assert _report(agent, taken).json()["status"] == "spooled", "a repeated receipt is idempotent"
    assert _report(agent, taken, "failed", "Бумага").status_code == 409
    assert admin.get(CARD).json()["prints"][0]["status"] == "spooled"
    with sessions() as session:
        assert session.scalar(select(DocumentPrintJobRow.finished_at).where(DocumentPrintJobRow.id == UUID(job["id"])))


def test_another_agent_and_a_person_cannot_take_or_answer_print_jobs(stand):
    admin, agent, _clock, _sessions, _read = stand
    _print(admin, _pdf())
    assert admin.post(DOC_CLAIM, headers=_csrf(admin), json={"machine_id": PC, "printers": [MFP]}).status_code == 403
    other = _bearer(_issue(admin, scopes=("labels:print", "scan:upload"), name="Другой ПК")["token"])
    other["X-Agent-Machine-Id"] = "other-pc"
    assert TestClient(app).post(DOC_CLAIM, headers=other, json={"machine_id": PC, "printers": [MFP]}).status_code == 403
    taken = _claim_doc(agent)
    answer = TestClient(app).post(f"/api/stock/documents/agent/jobs/{taken['id']}/result", headers=other,
                                  json={"machine_id": PC, "attempt": taken["attempt"], "outcome": "spooled"})
    assert answer.status_code == 403


def test_what_the_printer_cannot_take_is_refused_before_the_queue(stand):
    admin, _agent, _clock, sessions, _read = stand
    assert _print(admin, _pdf(), copies=51).status_code == 422
    assert _print(admin, _pdf(), copies=0).status_code == 422
    sheets = _print(admin, _pdf(11), copies=10)
    assert sheets.status_code == 422 and "100 листов" in sheets.json()["detail"], "110 sheets keep the agent too long"
    pages = _print(admin, _pdf(101))
    assert pages.status_code == 422 and "до 100" in pages.json()["detail"]
    text = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                      files={"file": ("a.txt", b"hello", "text/plain")})
    assert text.status_code == 422 and "PDF, JPG или PNG" in text.json()["detail"]
    unknown = _print(admin, _pdf(), printer="Нет такого")
    assert unknown.status_code == 422 and "не на связи" in unknown.json()["detail"]
    assert _login("operator").post(f"{CARD}/print-test", json={"printer": MFP}).status_code in (403, 401)
    with sessions() as session:
        assert session.scalars(select(DocumentPrintJobRow)).all() == []


def test_an_unanswered_job_becomes_unknown_and_a_late_receipt_still_counts(stand):
    admin, agent, clock, _sessions, _read = stand
    job = _print(admin, _pdf()).json()
    taken = _claim_doc(agent)
    clock.now += LEASE + timedelta(seconds=1)
    unknown = admin.get(f"/api/stock/devices/prints/{job['id']}").json()
    assert (unknown["status"], unknown["error"]) == ("unknown", NO_ANSWER)
    assert _claim_doc(agent) is None, "never printed twice"
    assert _report(agent, taken, "failed", "Нет бумаги").json()["status"] == "failed"
    assert admin.get(f"/api/stock/devices/prints/{job['id']}").json()["error"] == "Нет бумаги"


def test_a_pending_job_can_be_cancelled_and_then_is_never_taken(stand):
    admin, agent, _clock, _sessions, _read = stand
    job = _print(admin, _pdf()).json()
    cancelled = admin.delete(f"/api/stock/devices/prints/{job['id']}", headers=_csrf(admin)).json()
    assert cancelled["status"] == "cancelled"
    assert _claim_doc(agent) is None
    assert admin.delete(f"/api/stock/devices/prints/{uuid4()}", headers=_csrf(admin)).status_code == 404


def test_test_page_and_a_copy_of_a_scan_go_to_the_same_queue(stand):
    admin, agent, clock, _sessions, _read = stand
    test = admin.post(f"{CARD}/print-test", headers=_csrf(admin), json={"printer": MFP})
    assert test.status_code == 200, test.text
    assert (test.json()["title"], test.json()["source"], test.json()["pages"]) == ("Пробная страница", "test", 1)
    clock.now += timedelta(seconds=1)
    scan = _scan(admin)
    _claim_scan(agent)
    _send_scan(agent, scan["id"], _pdf(2))
    copy = admin.post(f"/api/stock/devices/scans/{scan['id']}/print", headers=_csrf(admin), json={"printer": MFP, "copies": 2})
    assert copy.status_code == 200, copy.text
    assert (copy.json()["source"], copy.json()["pages"], copy.json()["copies"]) == ("scan", 2, 2)
    assert [item["source"] for item in admin.get(CARD).json()["prints"]] == ["scan", "test"]


def test_the_printer_queue_must_be_reported_now(stand):
    admin, agent, _clock, _sessions, _read = stand
    beat(agent, printers=[{"name": "TSC MB341", "kind": "tspl"}])  # agent before 2.12.0: no document printer
    assert _print(admin, _pdf()).status_code == 422
    assert admin.get(CARD).json()["printers"] == [{"name": MFP, "driver": "Pantum BM2300 Series", "present": False}]


# --- label printer card ----------------------------------------------------------------------------------------


def test_the_label_printer_card_lists_recent_tsc_jobs(stand):
    admin, _agent, _clock, _sessions, _read = stand
    assert admin.post("/api/stock/labels/test", headers=_csrf(admin)).status_code == 200
    card = admin.get("/api/stock/devices/labels").json()
    assert card["agent"]["queue"] == 1 and card["online"] is False, "no TSC agent has asked for jobs"
    job = card["jobs"][0]
    assert (job["what"], job["copies"], job["by"], job["status"], job["lot_id"]) == ("Пробная этикетка", 1, "Admin", "pending", None)


# --- tiles ------------------------------------------------------------------------------------------------------


def test_model_names_drop_the_noise_words():
    assert model_of("Pantum BM2300 Series Scanner") == "Pantum BM2300"
    assert model_of("TSC MB341") == "TSC MB341"
    assert model_of("Scanner") == "Scanner"


def test_the_mfp_is_one_tile_named_by_its_model_and_the_tsc_names_itself(stand):
    _admin, _agent, _clock, sessions, _read = stand
    rows = [
        {"key": f"device:{PC}:scan:{SCANNER}", "kind": "device", "inventory": "", "name": "Сканер",
         "device": "Pantum BM2300 Series Scanner"},
        {"key": f"printer:{PC}:{MFP}", "kind": "printer", "inventory": "", "name": "Принтер", "device": MFP},
        {"key": f"printer:{PC}:TSC MB341", "kind": "printer", "inventory": "", "name": "Принтер этикеток",
         "device": "TSC MB341"},
        {"key": "machine:x", "kind": "machine", "inventory": "ОБ.019", "name": "Станок", "device": ""},
    ]
    with sessions() as session:
        assert {row.kind for row in session.scalars(select(PrinterRow))} == {"tspl", "document"}
        assert session.scalar(select(DeviceRow.device_id)) == SCANNER
        shown = stations(session, rows)
    assert [row["name"] for row in shown] == ["МФУ Pantum BM2300", "Принтер этикеток TSC MB341", "Станок"]
    assert shown[0]["station"] == {"kind": "mfp", "machine_id": PC, "scanners": [SCANNER], "printers": [MFP]}
    assert shown[1]["station"] == {"kind": "labels"} and "station" not in shown[2]


# --- review of PR #1005 -----------------------------------------------------------------------------------------


def _lease(agent: dict, job: dict, attempt: str | None = None):
    return TestClient(app).post(f"/api/stock/documents/agent/jobs/{job['id']}/lease", headers=agent,
                                json={"machine_id": PC, "attempt": attempt or job["attempt"]})


def test_the_agent_extends_the_lease_while_it_prints_and_only_its_own_attempt(stand):
    admin, agent, clock, _sessions, _read = stand
    assert _print(admin, _pdf(10), copies=10).status_code == 200, "100 sheets still go"
    job = admin.get(CARD).json()["prints"][0]
    taken = _claim_doc(agent)
    for _round in range(3):  # 12 minutes of printing, well past one lease
        clock.now += LEASE - timedelta(minutes=1)
        extended = _lease(agent, taken)
        assert extended.status_code == 200, extended.text
        assert extended.headers["content-type"] == "application/json; charset=utf-8"
        assert admin.get(f"/api/stock/devices/prints/{job['id']}").json()["status"] == "taken"
    assert _lease(agent, taken, attempt=str(uuid4())).status_code == 409, "a stale attempt does not keep the job"
    other = _bearer(_issue(admin, scopes=("labels:print", "scan:upload"), name="Другой ПК")["token"])
    other["X-Agent-Machine-Id"] = "other-pc"
    assert _lease(other, taken).status_code == 403
    assert admin.post(f"/api/stock/documents/agent/jobs/{job['id']}/lease", headers=_csrf(admin),
                      json={"machine_id": PC, "attempt": taken["attempt"]}).status_code == 403
    assert _report(agent, taken).json()["status"] == "spooled"
    assert _lease(agent, taken).status_code == 409, "an answered job is not printing any more"
    assert _report(agent, taken).json()["status"] == "spooled", "the repeated receipt changes nothing"
    assert _report(agent, taken, "failed", "Бумага").status_code == 409, "nor flips the final state"


def test_a_lease_that_ran_out_is_not_revived(stand):
    admin, agent, clock, _sessions, _read = stand
    job = _print(admin, _pdf()).json()
    taken = _claim_doc(agent)
    clock.now += LEASE + timedelta(seconds=1)
    assert _lease(agent, taken).status_code == 409
    assert admin.get(f"/api/stock/devices/prints/{job['id']}").json()["status"] == "unknown"
    assert _report(agent, taken).json()["status"] == "spooled", "the late receipt still says what happened"


def _png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("1", (width, height)).save(buffer, "PNG")
    return buffer.getvalue()


def test_a_huge_picture_is_refused_before_it_is_decoded(stand, monkeypatch):
    admin, _agent, _clock, sessions, _read = stand
    big = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                     files={"file": ("plan.png", _png(7000, 6000), "image/png")})
    assert big.status_code == 422 and "40 Мп" in big.json()["detail"]
    small = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                       files={"file": ("plan.png", _png(100, 100), "image/png")})
    assert small.status_code == 200 and small.json()["title"] == "plan.pdf"
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)  # Pillow's own bomb guard: 2× the limit is an error
    bomb = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                      files={"file": ("bomb.png", _png(100, 100), "image/png")})
    assert bomb.status_code == 422 and "слишком большая" in bomb.json()["detail"]
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 6000)  # between 1× and 2× Pillow warns; as an error — refused too
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        warned = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                            files={"file": ("bomb.png", _png(100, 100), "image/png")})
    assert warned.status_code == 422 and "слишком большая" in warned.json()["detail"]
    broken = admin.post(f"{CARD}/print", headers=_csrf(admin), params={"printer": MFP},
                        files={"file": ("broken.png", _png(10, 10)[:40], "image/png")})
    assert broken.status_code == 422
    with sessions() as session:
        assert len(session.scalars(select(DocumentPrintJobRow)).all()) == 1


def test_a_receipt_picture_is_still_kept_without_the_print_limits():
    from app.modules.warehouse.receipts_application import as_pdf

    name, kind, content = as_pdf("УПД.png", "image/png", _png(7000, 6000))
    assert (name, kind) == ("УПД.pdf", "application/pdf") and content.startswith(b"%PDF-")
    assert as_pdf("УПД.png", "image/png", b"PNG broken") == ("УПД.png", "image/png", b"PNG broken")


def test_a_retry_with_the_same_key_answers_the_same_job(stand):
    admin, agent, _clock, sessions, _read = stand
    content = _pdf(2)

    def upload(copies: int = 1, key: str = "k-upload", body: bytes = content):
        return admin.post(f"{CARD}/print", headers=_csrf(admin),
                          params={"printer": MFP, "copies": copies, "idempotency_key": key},
                          files={"file": ("Паспорт.pdf", body, "application/pdf")})

    first = upload()
    assert first.status_code == 200, first.text
    assert upload().json()["id"] == first.json()["id"], "the answer was lost: the retry prints nothing twice"
    assert upload(copies=2).status_code == 409, "the same key for another request"
    assert upload(body=_pdf(3)).status_code == 409
    assert upload(key="k-other").json()["id"] != first.json()["id"], "a new key is a new print"
    assert _print(admin, content).json()["id"] != first.json()["id"], "without a key every request prints"

    test = {"printer": MFP, "idempotency_key": "k-test"}
    page = admin.post(f"{CARD}/print-test", headers=_csrf(admin), json=test).json()
    assert admin.post(f"{CARD}/print-test", headers=_csrf(admin), json=test).json()["id"] == page["id"]

    scan = _scan(admin)
    _claim_scan(agent)
    _send_scan(agent, scan["id"], _pdf())
    copy = {"printer": MFP, "copies": 2, "idempotency_key": "k-copy"}
    made = admin.post(f"/api/stock/devices/scans/{scan['id']}/print", headers=_csrf(admin), json=copy).json()
    again = admin.post(f"/api/stock/devices/scans/{scan['id']}/print", headers=_csrf(admin), json=copy)
    assert again.json()["id"] == made["id"]
    assert admin.post(f"/api/stock/devices/scans/{scan['id']}/print", headers=_csrf(admin),
                      json={**copy, "copies": 3}).status_code == 409
    blank = admin.post(f"{CARD}/print-test", headers=_csrf(admin), json={"printer": MFP, "idempotency_key": " "})
    assert blank.status_code == 422
    with sessions() as session:
        assert len(session.scalars(select(DocumentPrintJobRow)).all()) == 5


def test_agent_answers_name_their_charset(stand):
    admin, agent, _clock, _sessions, _read = stand
    _print(admin, _pdf())
    claim = TestClient(app).post(DOC_CLAIM, headers=agent, json={"machine_id": PC, "printers": [MFP]})
    assert claim.headers["content-type"] == "application/json; charset=utf-8"
    assert claim.json()["job"]["title"] == "Паспорт.pdf"
    assert _report(agent, claim.json()["job"]).headers["content-type"] == "application/json; charset=utf-8"
    scan = TestClient(app).post(SCAN_CLAIM, headers=agent, json={"machine_id": PC, "kinds": ["scan"]})
    assert scan.headers["content-type"] == "application/json; charset=utf-8"


def test_an_older_card_still_asks_for_grey_300_dpi(stand):
    admin, agent, _clock, _sessions, _read = stand
    _scan(admin, color="gray", dpi=300)
    assert _claim_scan(agent)["settings"] == {"color": "gray", "dpi": 300}


def test_a_print_is_colour_unless_ч_б_is_chosen_and_the_agent_gets_it(stand):
    admin, agent, _clock, _sessions, _read = stand
    mono = admin.post(f"{CARD}/print?printer={MFP}&copies=1&idempotency_key=mono-1&color=false", headers=_csrf(admin),
                      files={"file": ("Акт.pdf", _pdf(), "application/pdf")})
    assert mono.status_code == 200, mono.text
    assert mono.json()["color"] is False
    test = admin.post(f"{CARD}/print-test", headers=_csrf(admin), json={"printer": MFP, "idempotency_key": "test-1"})
    assert test.json()["color"] is True
    # Оба задания поставлены в одну секунду тестовых часов: порядок выдачи не важен, важен цвет каждого.
    claimed = [TestClient(app).post(DOC_CLAIM, headers=agent, json={"machine_id": PC, "printers": [MFP]}).json()["job"]
               for _ in range(2)]
    assert {job["title"]: (job["color"], job["duplex"]) for job in claimed} == {
        "Акт.pdf": (False, False), "Пробная страница": (True, False)}
    # Тот же ключ, другой цвет — другой запрос.
    again = admin.post(f"{CARD}/print?printer={MFP}&copies=1&idempotency_key=mono-1&color=true", headers=_csrf(admin),
                       files={"file": ("Акт.pdf", _pdf(), "application/pdf")})
    assert again.status_code == 409


# --- one МФУ, one tile (owner 02.12.2026) -------------------------------------------------------------------------


def _fleet(sessions, now):
    """PC A: Canon iR C3326 + its ScanGear scanner; PC B: only a long-gone ScanGear; PC C: two printers and scanners."""
    from app.modules.warehouse.scan_agents import ScanAgentRow

    old = now - timedelta(days=3)
    with sessions() as session:
        for machine in ("pc-a", "pc-b", "pc-c"):
            session.add(ScanAgentRow(machine_id=machine, pc_name=machine.upper(), first_seen=old, last_seen=now))
        session.flush()

        def scanner(machine, device, name, seen):
            session.add(DeviceRow(machine_id=machine, kind="scan", device_id=device, name=name, present=seen == now, last_seen=seen))

        def printer(machine, name, seen=now):
            session.add(PrinterRow(machine_id=machine, name=name, driver=name, port="USB", kind="document", present=True, last_seen=seen))

        scanner("pc-a", "sg", "Color Network ScanGear 2 USB", now)
        printer("pc-a", "Canon iR C3326 UFR II")
        scanner("pc-b", "sg", "Color Network ScanGear 2 USB", old)
        scanner("pc-c", "hp", "HP LaserJet M428 Scanner", now)
        scanner("pc-c", "ep", "Epson DS-530 Scanner", now)
        printer("pc-c", "HP LaserJet M428 PCL 6")
        printer("pc-c", "Epson DS-530 Series")
        session.commit()


def _tile(machine, device, name):
    return {"key": f"device:{machine}:scan:{device}", "kind": "device", "inventory": "", "name": "Сканер", "device": name}


def _printer_tile(machine, name):
    return {"key": f"printer:{machine}:{name}", "kind": "printer", "inventory": "", "name": "Принтер", "device": name}


def test_a_pcs_scanner_goes_inside_its_printers_mfp_tile_and_a_stale_one_is_marked(stand):
    _admin, _agent, clock, sessions, _read = stand
    now = clock.now
    _fleet(sessions, now)
    rows = [_tile("pc-a", "sg", "Color Network ScanGear 2 USB"), _printer_tile("pc-a", "Canon iR C3326 UFR II"),
            _tile("pc-b", "sg", "Color Network ScanGear 2 USB"),
            _tile("pc-c", "hp", "HP LaserJet M428 Scanner"), _tile("pc-c", "ep", "Epson DS-530 Scanner"),
            _printer_tile("pc-c", "HP LaserJet M428 PCL 6"), _printer_tile("pc-c", "Epson DS-530 Series")]
    with sessions() as session:
        shown = stations(session, rows, now)
    by_name = {row["name"]: row for row in shown}
    assert [row["name"] for row in shown] == ["МФУ Canon iR C3326", "Сканер Color Network ScanGear 2 USB",
                                              "МФУ HP LaserJet M428", "МФУ Epson DS-530"]
    canon = by_name["МФУ Canon iR C3326"]
    assert canon["station"] == {"kind": "mfp", "machine_id": "pc-a", "scanners": ["sg"], "printers": ["Canon iR C3326 UFR II"]}
    assert canon["stale"] is False
    lonely = by_name["Сканер Color Network ScanGear 2 USB"]
    assert lonely["stale"] is True and lonely["station"]["printers"] == []
    assert by_name["МФУ HP LaserJet M428"]["station"]["scanners"] == ["hp"]
    assert by_name["МФУ Epson DS-530"]["station"]["scanners"] == ["ep"]


def test_a_stale_scanner_is_not_folded_into_a_live_mfp(stand):
    _admin, _agent, clock, sessions, _read = stand
    now = clock.now
    _fleet(sessions, now)
    with sessions() as session:
        session.get(DeviceRow, ("pc-a", "scan", "sg")).last_seen = now - timedelta(hours=30)
        session.commit()
        shown = stations(session, [_tile("pc-a", "sg", "Color Network ScanGear 2 USB"),
                                   _printer_tile("pc-a", "Canon iR C3326 UFR II")], now)
    assert [(row["name"], row["stale"]) for row in shown] == [("Сканер Color Network ScanGear 2 USB", True),
                                                              ("Принтер документов Canon iR C3326", False)]
