"""«Данные отправок → УПД сканом или файлом ЭДО» (owner 28.10.2026): the warehouse scan machinery under the SHIPPING edit
right, scoped to a shipment, and the answer landing in the shipment (УПД file, type, №, date, invoice №)."""

from __future__ import annotations

import io
import itertools
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pypdf import PdfWriter
from sqlalchemy import select, update

from app.main import app
from app.modules.shipping.domain import ShipmentStatus, UpdType
from app.modules.shipping.infrastructure import ShipmentRow, SqlAlchemyShippingUnitOfWork
from app.modules.warehouse import scan_agents, scan_jobs, scan_recognition
from app.modules.warehouse.infrastructure import WarehouseReceiptFileRow
from app.modules.warehouse.scan_jobs import ScanJobRow
from app.modules.warehouse.scan_reading import model_view, reading_json
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from tests.factories import Actor
from tests.shipping.test_documents_api import _shipment, _stocked
from tests.warehouse.test_receipt_llm import PAGE_1, PAGE_2
from tests.warehouse.test_receipts import NOW, stand  # noqa: F401 — fixture
from tests.warehouse.test_scan_foreign import BILL

EDO = (Path(__file__).parents[1] / "purchasing" / "fixtures" / "edo" / "upd-503.xml").read_bytes()
PDF = b"%PDF-1.4\n% scan of a paper UPD\n"


def _as(role: str = "pm", name: str = "Ульяна", **permissions: str) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name=name, department="Менеджмент"), email="pm@example.test", roles=frozenset({role}),
        permissions=permissions,
    )


@pytest.fixture()
def desk(stand):  # noqa: F811
    client, sessions = stand
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    _as(shipping="edit", scan="edit")
    yield client, sessions
    del app.state.shipping_uow_factory


def _new_shipment(client, **extra):
    _as("admin", shipping="edit", scan="edit")  # packing is the storekeeper's / admin's; the УПД is the manager's
    good = _stocked(client, accepted="5")
    made = _shipment(client, [{"good_id": good["id"], "quantity": "5"}], **{"upd_type": None, "upd_number": "", **extra})
    _as(shipping="edit", scan="edit")
    return made


def _paper_scan(sessions) -> str:
    file_id = uuid4()
    with sessions() as session:
        session.add(WarehouseReceiptFileRow(id=file_id, file_name="УПД.pdf", content_type="application/pdf", size=len(PDF),
                                            content=PDF, uploaded_by="Кладовщик", uploaded_at=NOW, recognition=""))
        session.commit()
    return f"/api/stock/receipts/files/{file_id}"


def _url(shipment, tail: str) -> str:
    return f"/api/shipping/shipments/{shipment['id']}/upd-scan/{tail}"


def _documents(client, shipment, **changed) -> dict:
    """The УПД fields saved in the card, as the card does it."""
    fields = {key: shipment[key] for key in ("upd_type", "upd_number", "upd_date", "upd_url", "track_number")} | changed
    response = client.put(f"/api/shipping/shipments/{shipment['id']}/documents", json={"version": shipment["version"], **fields})
    assert response.status_code == 200, response.text
    return response.json()["shipment"]


def _get(client, shipment):
    return next(item for item in client.get("/api/shipping/shipments").json()["shipments"] if item["id"] == shipment["id"])


@pytest.mark.parametrize("scanner_count", [1, 2])
def test_the_manager_with_the_shipping_right_scans_but_a_storekeeper_only_and_a_viewer_are_refused(desk, scanner_count):
    client, sessions = desk
    shipment = _new_shipment(client)
    scan_agents.heartbeat(app.state.warehouse_uow_factory(), machine_id="shipping-pc", pc_name="TEST",
                          version="2.2.0", ip_seen="testclient", ip_lan="",
                          scanners=[{"id": "shipping-scanner", "name": "Тестовый сканер"},
                                    {"id": "shipping-other", "name": "Другой сканер"}][:scanner_count], now=NOW)
    started = client.post(_url(shipment, "jobs"))
    if scanner_count == 2:
        assert started.status_code == 200 and started.json()["status"] == "choose", started.text
        with sessions() as session:
            assert session.scalars(select(ScanJobRow)).first() is None, "multiple scanners need an explicit choice"
        started = client.post(_url(shipment, "jobs"), json={"agent_id": "shipping-pc", "target_scanner": "shipping-scanner"})
    assert started.status_code == 200 and started.json()["status"] == "pending", started.text
    with sessions() as session:
        job = session.get(ScanJobRow, UUID(started.json()["id"]))
        assert (job.target_machine_id, job.target_scanner) == ("shipping-pc", "shipping-scanner")
        assert job.requester_id is not None
        assert len(session.scalars(select(ScanJobRow)).all()) == 1
    polled = client.get(_url(shipment, f"jobs/{started.json()['id']}")).json()
    assert polled["status"] == "pending" and polled["result"] is None
    assert client.delete(_url(shipment, f"jobs/{started.json()['id']}")).json()["status"] == "failed"

    for permissions in ({"warehouse": "edit"}, {"shipping": "view"}):
        _as(**permissions)
        for method, tail in (("POST", "jobs"), ("GET", f"jobs/{uuid4()}"), ("DELETE", f"jobs/{uuid4()}"),
                             ("POST", "file"), ("POST", "merge"), ("POST", "apply")):
            assert client.request(method, _url(shipment, tail), json={}).status_code == 403, (permissions, method, tail)
    _as(shipping="edit")  # the shipping right without «Сканирование документов»: no scanner, «Файл…» stays
    for method, tail in (("POST", "jobs"), ("GET", f"jobs/{uuid4()}"), ("DELETE", f"jobs/{uuid4()}")):
        response = client.request(method, _url(shipment, tail), json={})
        assert response.status_code == 403 and "Сканирование" in response.text, (method, tail)
    assert client.post(_url(shipment, "file"), json={}).status_code != 403


def test_no_agent_is_answered_as_the_warehouse_does_and_an_unknown_shipment_is_404(desk):
    client, _ = desk
    shipment = _new_shipment(client)
    assert client.post(_url(shipment, "jobs")).json()["status"] == "no_agent"
    assert client.post(f"/api/shipping/shipments/{uuid4()}/upd-scan/jobs").status_code == 404


def test_an_edo_xml_is_read_exactly_and_lands_in_the_shipment_with_its_number_date_and_the_projects_invoice(desk):
    client, _ = desk
    shipment = _new_shipment(client)

    read = client.post(_url(shipment, "file"), files={"file": ("upd.xml", EDO, "application/xml")})
    assert read.status_code == 200, read.text
    answer = read.json()["result"]
    assert answer["recognised"]["upd_number"] == "РЭ-0915"

    applied = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": answer["scan_file"], "upd_number": answer["recognised"]["upd_number"],
        "upd_date": answer["recognised"]["upd_date"], "invoice_number": answer["recognised"]["invoice_number"],
    })
    assert applied.status_code == 200, applied.text
    body = applied.json()
    result = body["shipment"]
    assert body["status"] == "applied" and body["invoice"] == "РЭ-777"
    assert (result["upd_type"], result["upd_number"], result["upd_date"]) == ("ЭДО", "РЭ-0915", "2026-09-15")
    assert result["version"] == shipment["version"] + 2
    assert result["upd_url"].startswith("/api/shipping/files/")
    downloaded = client.get(result["upd_url"])
    assert downloaded.status_code == 200 and downloaded.content == EDO
    card = client.get("/api/shipping/project-addressee", params={"project": "591К.3"}).json()["addressee"]
    assert card["invoice"] == "РЭ-777"


def test_a_paper_scan_becomes_the_paper_upd_file_and_a_filled_invoice_is_kept(desk):
    client, sessions = desk
    shipment = _new_shipment(client)
    client.put("/api/shipping/project-addressee", json={"project": "591К.3", "invoice": "СЧ-1"})
    shipment = _get(client, shipment)

    applied = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "771", "upd_date": "2026-10-20",
        "invoice_number": "СЧ-45",
    }).json()

    assert applied["invoice"] == ""
    result = applied["shipment"]
    assert (result["upd_type"], result["upd_number"], result["upd_date"]) == ("БУМАГА", "771", "2026-10-20")
    assert client.get(result["upd_url"]).content == PDF
    assert client.get("/api/shipping/project-addressee", params={"project": "591К.3"}).json()["addressee"]["invoice"] == "СЧ-1"



def test_a_pdf_exported_from_edo_stays_edo_when_the_type_is_edo(desk):
    client, sessions = desk
    shipment = _get(client, _new_shipment(client))

    applied = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "772", "upd_date": "2026-10-21",
        "edo": True,
    }).json()

    result = applied["shipment"]
    assert (result["upd_type"], result["upd_number"]) == ("ЭДО", "772")
    assert client.get(result["upd_url"]).content == PDF

@pytest.mark.parametrize(("chosen", "expected"), [("ЭДО", "ЭДО"), ("БУМАГА", "БУМАГА"), ("БЕЗ УПД", "БУМАГА")])
def test_a_scan_file_keeps_edo_and_paper_and_makes_a_no_upd_shipment_paper(desk, chosen, expected):
    client, sessions = desk
    shipment = _get(client, _new_shipment(client, upd_type=chosen))
    assert shipment["upd_type"] == chosen

    applied = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "773", "upd_date": "2026-10-22",
    }).json()

    result = applied["shipment"]
    assert (result["upd_type"], result["upd_number"]) == (expected, "773")
    assert client.get(result["upd_url"]).content == PDF


def test_a_different_number_already_on_the_shipment_is_never_overwritten_silently(desk):
    client, sessions = desk
    shipment = _new_shipment(client, upd_number="ОТ РУКИ-5")
    scan = _paper_scan(sessions)
    ask = {"version": shipment["version"], "scan_file": scan, "upd_number": "771", "upd_date": "2026-10-20"}

    conflict = client.post(_url(shipment, "apply"), json=ask).json()
    assert conflict == {"status": "conflict", "current": "ОТ РУКИ-5", "found": "771"}
    assert _get(client, shipment)["upd_number"] == "ОТ РУКИ-5" and _get(client, shipment)["upd_url"] == ""

    kept = client.post(_url(shipment, "apply"), json={**ask, "number": "keep"}).json()["shipment"]
    assert (kept["upd_number"], kept["upd_date"], kept["upd_type"]) == ("ОТ РУКИ-5", None, "БУМАГА") and kept["upd_url"]

    replaced = client.post(_url(shipment, "apply"), json={**ask, "version": kept["version"], "number": "replace"}).json()["shipment"]
    assert (replaced["upd_number"], replaced["upd_date"]) == ("771", "2026-10-20")


MINE, THEIRS = ("771", "2026-10-20"), ("ПД-9", "2026-11-05")
STATES = ("unchanged", "changed", "filled", "same")  # by a colleague since the scan was started; «filled» — was empty before


@pytest.mark.parametrize("field", ["number", "date", "file"])
@pytest.mark.parametrize("state", STATES)
def test_a_value_changed_since_the_scan_was_started_is_never_replaced_without_a_word(desk, field, state):
    """«Внести ещё раз» goes with the fresh version: what a colleague entered meanwhile is named with who and when, nothing
    is written until the person agrees; an untouched or an equal value asks nothing."""
    client, sessions = desk
    if field == "file" and state == "same":
        pytest.skip("a new scan is never the same file")
    shipment = _new_shipment(client, upd_number="771", upd_date="2026-01-01" if field == "date" and state != "filled" else None)
    if field == "file" and state != "filled":
        shipment = client.post(_url(shipment, "apply"), json={"version": shipment["version"], "scan_file": _paper_scan(sessions)}).json()["shipment"]
    if field == "number" and state == "filled":
        shipment = _documents(client, shipment, upd_number="")
    seen = {key: shipment[key] for key in ("upd_number", "upd_date", "upd_url")}
    _as(name="Ольга", shipping="edit", scan="edit")
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(minutes=5)
    if state != "unchanged":
        if field == "file":
            shipment = client.post(_url(shipment, "apply"), json={"version": shipment["version"], "scan_file": _paper_scan(sessions), "number": "keep"}).json()["shipment"]
        else:
            value = (MINE if state == "same" else THEIRS)[field == "date"]
            shipment = _documents(client, shipment, **{f"upd_{field}": value})
    _as(shipping="edit", scan="edit")
    body = {"version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": MINE[0], "upd_date": MINE[1], "seen": seen}
    first = client.post(_url(shipment, "apply"), json=body).json()
    if state in ("unchanged", "same"):
        assert first["status"] == "applied"
        return
    assert first["status"] == "held" and _get(client, shipment) == shipment, "nothing is written"
    [held] = [change for change in first["changes"] if change["changed"]]
    assert held["field"] == field and held["by"] == "Ольга" and held["at"], held
    assert held["before"] == shipment[{"number": "upd_number", "date": "upd_date", "file": "upd_url"}[field]] != ""
    assert held["after"] == {"number": MINE[0], "date": MINE[1], "file": None}[field]
    done = client.post(_url(shipment, "apply"), json={**body, "agreed": True, "number": "replace"}).json()["shipment"]
    assert (done["upd_number"], done["upd_date"]) == MINE and done["upd_url"] != shipment["upd_url"]
    assert client.post(_url(shipment, "apply"), json={**body, "agreed": True}).status_code == 409, "agreed to what was shown, not to what came after"


OLD, NEW, BY = ("771", date(2026, 1, 1), "/f/old"), ("772", date(2026, 10, 20)), ("ПД-9", date(2026, 11, 5), "/f/olga")
# what a value was when the scan was started and what it is now: (before, now)
NUMBERS = {"empty": ("", ""), "same": (NEW[0], NEW[0]), "different": (OLD[0], OLD[0]), "changed": (OLD[0], BY[0]), "filled": ("", BY[0]),
           "cleared": (OLD[0], ""), "made equal": (OLD[0], NEW[0])}
DATES = {"empty": (None, None), "different": (OLD[1], OLD[1]), "changed": (OLD[1], BY[1]), "filled": (None, BY[1]), "made equal": (OLD[1], NEW[1])}
FILES = {"none": ("", ""), "kept": (OLD[2], OLD[2]), "changed": (OLD[2], BY[2]), "filled": ("", BY[2]), "removed": (OLD[2], "")}
TYPES = {"paper": (UpdType.PAPER, UpdType.PAPER), "no upd by a colleague": (UpdType.PAPER, UpdType.NONE)}


@pytest.mark.parametrize("number", NUMBERS)
@pytest.mark.parametrize("kind", TYPES)
def test_no_combination_of_changes_loses_a_value_without_a_question(desk, number, kind):
    """№ × date × file × type, each as it was, changed, filled, removed or made equal to the document: whatever a colleague
    touched and the document would replace is one question naming EVERY value that goes; a № that only differs is always
    asked about; nothing is written before the answer."""
    client, sessions = desk
    shipment, scan = _new_shipment(client), _paper_scan(sessions)
    version = shipment["version"]

    def put(values) -> tuple:
        nonlocal version
        version += 1
        with sessions() as session:
            session.execute(update(ShipmentRow).where(ShipmentRow.id == UUID(shipment["id"])).values(
                upd_number=values[0], upd_date=values[1], upd_url=values[2], upd_type=values[3].value, version=version))
            session.commit()

    def now() -> tuple:
        with sessions() as session:
            row = session.get(ShipmentRow, UUID(shipment["id"]))
            return row.upd_number, row.upd_date, row.upd_url, row.upd_type, row.version

    for day, file in itertools.product(DATES, FILES):
        case = (number, day, file, kind)
        before, after = zip(NUMBERS[number], DATES[day], FILES[file], TYPES[kind])
        put(before)
        put(after)
        body = {"version": version, "scan_file": scan, "upd_number": NEW[0], "upd_date": NEW[1].isoformat(), "seen": {
            "upd_number": before[0], "upd_date": before[1] and before[1].isoformat(), "upd_url": before[2], "upd_type": before[3].value}}
        untouched = now()

        def send(**said):
            return client.post(_url(shipment, "apply"), json={**body, **said}).json()

        goes = {"file"} | ({"number"} if after[0] != NEW[0] else set()) | ({"date"} if after[1] != NEW[1] else set()) \
            | ({"type"} if after[3] is not UpdType.PAPER else set())
        theirs = {name for name, was, is_now in zip(("number", "date", "file", "type"), before, after) if was != is_now} & goes
        answer = send()
        if theirs:
            assert answer["status"] == "held", case
            assert {change["field"] for change in answer["changes"]} == goes and {change["field"] for change in answer["changes"] if change["changed"]} == theirs, case
            assert send(number="replace")["status"] == "held" and now() == untouched, case
            answer = send(agreed=True, number="replace")
        elif after[0] and after[0] != NEW[0]:
            assert answer == {"status": "conflict", "current": after[0], "found": NEW[0]}, case
            for unasked in ({}, {"asked": ""}, {"asked": "другой"}):  # «replace» nobody was asked about is not an answer
                assert send(number="replace", **unasked)["status"] == "conflict" and now() == untouched, case
            answer = send(number="replace", asked=after[0])
        assert answer["status"] == "applied", (case, answer)
        version = answer["shipment"]["version"]
        assert now()[:2] == NEW and now()[3] == "БУМАГА" and now()[2] not in (before[2], after[2]), case


@pytest.mark.parametrize("status", [ShipmentStatus.CLOSED, ShipmentStatus.CANCELLED])
def test_a_closed_or_cancelled_shipment_is_refused_before_any_question(desk, status):
    client, sessions = desk
    shipment = _new_shipment(client, upd_number="771")
    with sessions() as session:
        session.execute(update(ShipmentRow).where(ShipmentRow.id == UUID(shipment["id"])).values(status=status.value))
        session.commit()
    body = {"version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "772"}
    for more in ({}, {"seen": {"upd_number": "", "upd_date": None, "upd_url": "/f"}}):
        refused = client.post(_url(shipment, "apply"), json={**body, **more})
        assert refused.status_code == 422 and "закрыта или отменена" in refused.json()["detail"], more


@pytest.mark.parametrize("document", [[BILL, PAGE_1], [PAGE_1, BILL, PAGE_2], [PAGE_1, PAGE_2, BILL], [BILL]], ids=["first", "middle", "last", "only"])
@pytest.mark.parametrize("typed", ["", "ПД-9"])
def test_a_document_with_a_sheet_that_is_no_upd_gives_the_shipment_its_file_only(desk, document, typed):
    """Whatever the request asks for — the window, the card's «Загрузить», an older screen: no №, date or invoice."""
    client, sessions = desk
    shipment = _new_shipment(client, upd_number=typed)
    scan = _paper_scan(sessions)
    with sessions() as session:
        session.execute(update(WarehouseReceiptFileRow).values(recognition=reading_json(model_view(document))))
        session.commit()
    for more in ({}, {"number": "replace"}, {"seen": {"upd_number": typed, "upd_date": None, "upd_url": shipment["upd_url"]}, "asked": typed, "number": "replace"}):
        body = {"version": shipment["version"], "scan_file": scan, "upd_number": "А-17", "upd_date": "2026-10-20", "invoice_number": "900", **more}
        if "seen" in more:
            body["seen"]["upd_url"] = shipment["upd_url"]
        answer = client.post(_url(shipment, "apply"), json=body).json()
        assert answer["status"] == "applied" and answer["invoice"] == "", answer
        shipment = answer["shipment"]
        assert (shipment["upd_number"], shipment["upd_date"]) == (typed, None) and shipment["upd_url"]
        assert "не УПД" in answer["remark"] or "не похож на УПД" in answer["remark"]
        assert "№ и дата из него не внесены" in answer["remark"] and "900" not in answer["remark"]


@pytest.mark.parametrize("steps", [steps for count in (0, 1, 2, 3) for steps in itertools.product(("reread", "page"), repeat=count)], ids=lambda steps: "-".join(steps) or "none")
@pytest.mark.parametrize("purged", [False, True], ids=["at once", "a month between"])
def test_a_bill_later_read_as_upd_never_gives_the_shipment_its_number(desk, monkeypatch, steps, purged):
    """The bill scanned; «Прочитать заново» calls it УПД; «+ Страница» glues the next sheet to it, in any order: the file only."""
    client, sessions = desk
    shipment = _new_shipment(client)
    _as(shipping="edit", scan="edit", warehouse="edit", receiving="edit")
    said, more = [BILL], [0]  # the bill and the pages glued after it
    monkeypatch.setattr(scan_recognition, "_read_file", lambda *_args: model_view([*said, *[PAGE_1] * more[0]]))

    def upload() -> dict:
        content = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(595, 842)
        writer.write(content)
        job = client.post(_url(shipment, "file"), files={"file": ("лист.pdf", content.getvalue(), "application/pdf")}).json()
        return client.get(_url(shipment, f"jobs/{job['id']}")).json()["result"]

    answer = upload()
    sheets = [answer["scan_file"]]
    said[:] = [{**BILL, "docKind": "UPD"}]  # from now on every reading of the bill calls it УПД

    def month() -> None:
        with sessions() as session:
            old = shop_now() - timedelta(days=31)
            session.execute(update(ScanJobRow).values(created_at=old, claimed_at=old, finished_at=old))
            session.commit()
        scan_jobs.claim(app.state.warehouse_uow_factory(), now=shop_now(), machine_id="pc")

    for step in steps:
        if purged:
            month()
        if step == "reread":
            more[0] = len(sheets) - 1
            job = client.post("/api/stock/receipts/scan-reread", json={"file": answer["scan_file"]}).json()
            assert "id" in job, job
            answer = client.get(f"/api/stock/receipts/scan-jobs/{job['id']}").json()["result"]
        else:
            with monkeypatch.context() as next_page:
                next_page.setattr(scan_recognition, "_read_file", lambda *_args: model_view([PAGE_1]))
                sheets.append(upload()["scan_file"])
            merged = client.post(_url(shipment, "merge"), json={"files": sheets}).json()
            answer = merged["result"] or client.get(_url(shipment, f"jobs/{merged['id']}")).json()["result"]
        assert answer["foreign"], step
    assert answer["recognised"]["upd_number"], "the reading has a number to write"
    if purged:
        month()
    laid = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": answer["scan_file"], "upd_number": answer["recognised"]["upd_number"],
        "upd_date": answer["recognised"]["upd_date"], "invoice_number": answer["recognised"]["invoice_number"], "number": "replace"}).json()
    assert laid["status"] == "applied" and "№ и дата из него не внесены" in laid["remark"] and laid["invoice"] == ""
    assert (laid["shipment"]["upd_number"], laid["shipment"]["upd_date"]) == ("", None) and laid["shipment"]["upd_url"]


def test_a_kept_number_asks_about_the_file_only_and_a_removed_file_is_a_change_too(desk):
    client, sessions = desk
    shipment = _new_shipment(client, upd_number="771")
    first = client.post(_url(shipment, "apply"), json={"version": shipment["version"], "scan_file": _paper_scan(sessions), "number": "keep"}).json()["shipment"]
    seen = {key: first[key] for key in ("upd_number", "upd_date", "upd_url")}
    removed = _documents(client, first, upd_number="ПД-9", upd_url="")
    body = {"version": removed["version"], "scan_file": _paper_scan(sessions), "upd_number": "771", "upd_date": "2026-10-20", "seen": seen, "number": "keep"}
    held = client.post(_url(shipment, "apply"), json=body).json()
    assert [(change["field"], change["before"], change["changed"]) for change in held["changes"]] == [("file", "", True)]
    assert client.post(_url(shipment, "apply"), json={**body, "agreed": True}).json()["shipment"]["upd_number"] == "ПД-9"


def test_the_same_number_is_not_a_conflict(desk):
    client, sessions = desk
    shipment = _new_shipment(client, upd_number="771")
    applied = client.post(_url(shipment, "apply"), json={
        "version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "771", "upd_date": "2026-10-20",
    }).json()
    assert applied["status"] == "applied" and applied["shipment"]["upd_date"] == "2026-10-20"


def test_a_stale_version_is_409_and_nothing_changes_and_a_missing_scan_is_404(desk):
    client, sessions = desk
    shipment = _new_shipment(client)
    scan = _paper_scan(sessions)

    stale = client.post(_url(shipment, "apply"), json={"version": shipment["version"] + 5, "scan_file": scan, "upd_number": "1"})
    gone = client.post(_url(shipment, "apply"), json={"version": shipment["version"],
                                                      "scan_file": "/api/stock/receipts/files/" + str(uuid4())})
    assert stale.status_code == 409
    assert gone.status_code == 404
    assert _get(client, shipment)["version"] == shipment["version"] and _get(client, shipment)["upd_url"] == ""


def test_a_scan_that_is_not_a_upd_leaves_no_number_and_no_date_behind(desk):
    """Старая запись очереди сканов с непроверенным содержимым: файлу отказано — и № с датой из неё в отправку не легли."""
    client, sessions = desk
    shipment = _new_shipment(client)
    scan = _paper_scan(sessions)
    with sessions() as session:
        session.execute(update(WarehouseReceiptFileRow).values(content=b"hello"))
        session.commit()
    before = _get(client, shipment)
    refused = client.post(_url(shipment, "apply"), json={"version": shipment["version"], "scan_file": scan, "upd_number": "771", "upd_date": "2026-10-20",
                                                         "invoice_number": "12"})
    assert refused.status_code == 422 and "не файл УПД" in refused.json()["detail"]
    assert _get(client, shipment) == before


def test_the_apply_is_audited_like_the_upd_file_upload(desk):
    client, sessions = desk
    shipment = _new_shipment(client)
    client.post(_url(shipment, "apply"), json={"version": shipment["version"], "scan_file": _paper_scan(sessions), "upd_number": "9"})
    from app.shared.persistence import AuditEventRow

    with sessions() as session:
        kinds = {row.event_type for row in session.scalars(select(AuditEventRow))}
    assert {"shipping.documents_updated", "shipping.upd_attached"} <= kinds
