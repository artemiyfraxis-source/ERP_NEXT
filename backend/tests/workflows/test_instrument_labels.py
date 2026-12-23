from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID, uuid4

from PIL import Image
import pytest
from sqlalchemy import select

from app.main import app
from app.modules.warehouse.infrastructure import SqlAlchemyLabelSettings, SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelAgentRow, LabelJobRow
from app.modules.warehouse.labels.render import render
from app.modules.warehouse.labels.settings import PrintSettings
from app.modules.warehouse.labels.template import LabelContent, parse_template
from app.modules.warehouse.labels_application import effective_label_settings, tspl_job
from app.modules.production.traceability import InstrumentKind, InstrumentStatus, MeasurementInstrument
from app.shared.persistence import AuditEventRow
from app.workflows import instrument_labels
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_instruments_api import _as, create

BASE = "/api/production/instruments"
NOW = datetime(2026, 9, 22, 9)


@pytest.mark.parametrize("serial,prefix", [("S-322.1", "Зав. № "), ("ADP-ss-26-034", "Зав. № "),
    ("N8B139", "Зав. № "), ("26030095", "Зав. № ")])  # owner 18.11: every serial reads «Зав. №»
def test_label_workflow_classifies_new_legacy_and_vendor_serials(serial, prefix):
    item = MeasurementInstrument(id=uuid4(), version=1, inventory_number="СИ.034", name="Переходник",
        instrument_type="Принадлежность", kind=InstrumentKind.ACCESSORY, status=InstrumentStatus.ACTIVE,
        verification_number=None, verified_at=None, verification_due=None, serial_number=serial)
    assert instrument_labels._content(item).value("serial_number") == prefix + serial


@pytest.mark.parametrize("name,model,series,norm,line", [
    ("Переходник SMA female–SMA female S-322", "S-322", "SMA", "mil-55339-55", "Ресурс 500 сочл. · −65…+165 °C"),
    ("Переход коаксиальный ADP1A-35F-35F", "ADP1A-35F-35F", "3.5mm", "adp1a-35", "Ресурс 3000 сочл. · −60…+85 °C"),  # tag
    # Unassigned VSWR norm: the SMA series' norm still gives resource and temperature (owner 04.12.2026).
    ("Переходник SMA female–SMA female S-322", "S-322", "SMA", "", "Ресурс 500 сочл. · −65…+165 °C"),
    ("Переходник SMA female–SMA female S-322", "S-322", "SMA", "escc-3402-003-sma", "Ресурс 500 сочл. · −65…+165 °C"),  # ESCC: temp from the SMA series norm
    ("Переходник BNC B-312", "B-312", "BNC", "iec-61169-8-bnc", "Ресурс 500 сочл. · −40…+155 °C"),
    ("Переходник F-322", "F-322", "F", "", ""),  # no series norm for F: no row
    ("Нагрузка", "", "", "", ""),
])
def test_label_resource_and_temperature_come_from_the_passport_spec(monkeypatch, name, model, series, norm, line):
    from app.modules.production.rf_interfaces import RfDetails, RfInterface

    item = MeasurementInstrument(id=uuid4(), version=1, inventory_number="СИ.034", name=name,
        instrument_type="Принадлежность", kind=InstrumentKind.ACCESSORY, status=InstrumentStatus.ACTIVE,
        verification_number=None, verified_at=None, verification_due=None, serial_number="S-322.1",
        doc_designation=model)
    ports = (RfInterface(series, "розетка", "гнездо", 50),) * 2 if series else ()
    details = RfDetails(ports, "adapter" if series else "unknown", norm_id=norm)

    class Repository:  # the card's RF details; no measurement
        def __init__(self, session): pass
        def get(self, instrument_id): return details
        def latest_characterization_file_ids(self, ids): return iter(())

    monkeypatch.setattr(instrument_labels, "RfRepository", Repository)
    monkeypatch.setattr(instrument_labels, "unrecorded_bench_result", lambda session, instrument_id: None)
    assert instrument_labels._content(item, object()).value("resource_line") == line


def setup(client, *, online=True, assigned=True):
    _as({"quality": "edit", "production": "view"})
    item = create(client, "СИ.034", name="SMA розетка – SMA розетка, S-322", serial_number="N8B139")
    sessions = app.state.production_uow_factory().session_factory
    if assigned:  # the norm is assigned per item (owner 18.11): MIL-PRF-55339/55 for these tests
        from app.modules.production.rf_infrastructure import RfRepository
        from app.modules.production.rf_interfaces import RfDetails, RfInterface
        with sessions.begin() as session:
            RfRepository(session).save(UUID(item["id"]), RfDetails(
                (RfInterface("SMA", "розетка", "гнездо", 50),) * 2, "adapter", norm_id="mil-55339-55"))
    if online:
        with sessions.begin() as session:
            session.add(LabelAgentRow(id=1, last_seen=NOW, host="Склад", printer="TSC"))
    return item, sessions


def jobs_and_audit(sessions):
    with sessions() as session:
        return (list(session.scalars(select(LabelJobRow))), list(session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "production.instrument_label_queued"))))


def test_single_copies_are_distinct_bitmap_jobs_and_audited(production_api):
    client, _ = production_api
    item, sessions = setup(client)
    response = client.post(f"{BASE}/{item['id']}/label", json={"copies": 3})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "queued" and body["copies"] == 3
    assert len(set(body["job_ids"])) == 3
    jobs, events = jobs_and_audit(sessions)
    assert {str(job.id) for job in jobs} == set(body["job_ids"])
    assert all(job.kind == "instrument" and job.copies == 1 and job.lot_id is None for job in jobs)
    assert all(b"BITMAP" in job.tspl and b"PRINT 1,1" in job.tspl for job in jobs)
    assert len(events) == 1 and events[0].aggregate_id == UUID(item["id"])
    assert events[0].details["job_ids"] == body["job_ids"]


def test_bulk_succeeds_without_warehouse_permissions(production_api):
    client, _ = production_api
    first, sessions = setup(client)
    second = create(client, "СИ.035", kind="Принадлежность", status="Действует", serial_number="ФР-035")
    response = client.post(f"{BASE}/labels", json={"ids": [first["id"], second["id"]], "copies": 2})
    assert response.status_code == 200, response.text
    jobs, events = jobs_and_audit(sessions)
    assert len(jobs) == len(response.json()["job_ids"]) == 4
    assert len(events) == 2
    assert client.get(f"{BASE}/label-agent").json()["online"] is True


def test_preview_is_png_in_default_58_by_30_and_does_not_enqueue(production_api):
    client, _ = production_api
    item, sessions = setup(client, online=False)
    response = client.get(f"{BASE}/{item['id']}/label.png")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "no-store"
    image = Image.open(BytesIO(response.content))
    assert image.width == round(58 * 300 / 25.4)
    assert image.height == round(30 * 300 / 25.4)
    assert jobs_and_audit(sessions) == ([], [])


@pytest.mark.parametrize("saved_size", [None, (58, 40), (100, 50)])
def test_designer_effective_format_saved_template_preview_and_print_agree(production_api, monkeypatch, saved_size):
    client, _ = production_api
    item, sessions = setup(client)
    monkeypatch.setattr(app.state, "warehouse_uow_factory", lambda: SqlAlchemyWarehouseUnitOfWork(sessions), raising=False)
    _as({"quality": "edit", "production": "view", "warehouse": "edit"})
    saved_settings = PrintSettings(width_mm=saved_size[0], height_mm=saved_size[1]) if saved_size else None
    if saved_settings is not None:
        with sessions.begin() as session:
            SqlAlchemyLabelSettings(session).save(saved_settings, NOW, "ОТК")
    view = client.get("/api/stock/labels/templates/instrument").json()
    settings = effective_label_settings(saved_settings, "instrument")
    assert view["current_format"] == f"{settings.width_mm:g}x{settings.height_mm:g}"
    if saved_size is None:
        assert view["current_format"] == "58x30"
        assert client.get("/api/stock/labels/templates/lot").json()["current_format"] == "58x40"
    template = {"elements": [{"id": "saved", "kind": "text", "text": "Сохранённый шаблон",
                              "x_mm": 2, "y_mm": 2, "w_mm": 54, "h_mm": 8, "font_mm": 2}]}
    route = f"/api/stock/labels/templates/instrument/{view['current_format']}"
    assert client.put(route, json={"template": template, "version": None}).status_code == 200
    designer_preview = client.post(route + "/preview", json={"template": template})
    actual_preview = client.get(f"{BASE}/{item['id']}/label.png")
    assert actual_preview.status_code == designer_preview.status_code == 200
    assert actual_preview.content == designer_preview.content
    image = Image.open(BytesIO(actual_preview.content))
    assert image.size == (round(settings.width_mm * settings.dpi / 25.4), round(settings.height_mm * settings.dpi / 25.4))
    assert client.post(f"{BASE}/{item['id']}/label", json={}).status_code == 200
    layout = render(parse_template(template, "instrument", view["current_format"]),
                    LabelContent("instrument", item["inventory_number"], {}), settings)
    jobs, _ = jobs_and_audit(sessions)
    assert len(jobs) == 1 and jobs[0].tspl == tspl_job(layout, settings, 1)


@pytest.mark.parametrize("case", ["absent", "old", "blank_printer", "future"])
def test_offline_agent_prevents_single_and_bulk_jobs(production_api, case):
    client, _ = production_api
    item, sessions = setup(client, online=False)
    if case != "absent":
        with sessions.begin() as session:
            session.add(LabelAgentRow(id=1, last_seen=NOW + timedelta(minutes=3) if case == "future" else NOW - timedelta(minutes=3),
                                      host="Склад", printer="" if case == "blank_printer" else "TSC"))
    assert client.get(f"{BASE}/label-agent").json()["online"] is False
    for path, data in [(f"/{item['id']}/label", {}), ("/labels", {"ids": [item["id"]]})]:
        response = client.post(BASE + path, json=data)
        assert response.status_code == 409 and response.json()["detail"] == instrument_labels.OFFLINE
    assert jobs_and_audit(sessions) == ([], [])


@pytest.mark.parametrize("permissions", [{"production": "edit"}, {"production": "view", "quality": "view"}, {}])
def test_print_and_agent_status_require_quality_edit(production_api, permissions):
    client, _ = production_api
    item, sessions = setup(client)
    _as(permissions)
    assert client.get(f"{BASE}/label-agent").status_code == 403
    assert client.post(f"{BASE}/{item['id']}/label", json={}).status_code == 403
    assert client.post(f"{BASE}/labels", json={"ids": [item["id"]]}).status_code == 403
    assert jobs_and_audit(sessions) == ([], [])


def test_preview_uses_registry_read_auth_and_missing_returns_404(production_api):
    client, _ = production_api
    item, _ = setup(client)
    _as({"production": "view"})
    assert client.get(f"{BASE}/{item['id']}/label.png").status_code == 200
    assert client.get(f"{BASE}/{uuid4()}/label.png").status_code == 404
    _as({})
    assert client.get(f"{BASE}/{item['id']}/label.png").status_code == 403


@pytest.mark.parametrize("copies", [0, 6, 1.5, True, "2"])
def test_invalid_copies_rejected(production_api, copies):
    client, _ = production_api
    item, sessions = setup(client)
    assert client.post(f"{BASE}/{item['id']}/label", json={"copies": copies}).status_code == 422
    assert client.post(f"{BASE}/labels", json={"ids": [item["id"]], "copies": copies}).status_code == 422
    assert jobs_and_audit(sessions) == ([], [])


@pytest.mark.parametrize("case", ["empty", "duplicates", "ids_cap", "physical_cap"])
def test_bulk_bounds_rejected_without_writes(production_api, case):
    client, _ = production_api
    item, sessions = setup(client)
    body = {"ids": [], "copies": 1}
    if case == "duplicates": body["ids"] = [item["id"], item["id"]]
    if case == "ids_cap": body["ids"] = [str(uuid4()) for _ in range(201)]
    if case == "physical_cap": body = {"ids": [str(uuid4()) for _ in range(41)], "copies": 5}
    assert client.post(f"{BASE}/labels", json=body).status_code == 422
    assert jobs_and_audit(sessions) == ([], [])


def test_missing_item_rolls_back_prior_jobs_and_audit(production_api):
    client, _ = production_api
    item, sessions = setup(client)
    response = client.post(f"{BASE}/labels", json={"ids": [item["id"], str(uuid4())]})
    assert response.status_code == 404
    assert jobs_and_audit(sessions) == ([], [])


def test_second_enqueue_failure_rolls_back_entire_batch(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    original = instrument_labels.add_job
    calls = 0
    def fail(session, **kwargs):
        nonlocal calls
        calls += 1
        job = original(session, **kwargs)
        session.flush()
        if calls == 2:
            raise ValueError("Ошибка печати")
        return job
    monkeypatch.setattr(instrument_labels, "add_job", fail)
    assert client.post(f"{BASE}/{item['id']}/label", json={"copies": 2}).status_code == 422
    assert jobs_and_audit(sessions) == ([], [])


def test_agent_aware_and_naive_time_match(production_api):
    client, _ = production_api
    _, sessions = setup(client)
    with sessions() as session:
        assert instrument_labels.label_agent_in(session, datetime(2026, 9, 22, 7, tzinfo=UTC))["online"]  # 09:00 цеха (UTC+2)
        assert instrument_labels.label_agent_in(session, NOW + timedelta(minutes=2))["online"]
        assert not instrument_labels.label_agent_in(session, NOW + timedelta(minutes=2, seconds=1))["online"]
        # 22.12.2026: the agent polled while a long request worked — its heartbeat is later than the request's `now`.
        assert instrument_labels.label_agent_in(session, NOW - timedelta(seconds=4))["online"]


def queue(sessions, item, now, **kwargs):
    from app.shared.events import Actor
    with sessions.begin() as session:
        return instrument_labels.queue_instrument_labels_in(
            session, [UUID(item["id"])], 1, Actor(id=uuid4(), name="ОТК", department="ОТК"), now, **kwargs)


def content(monkeypatch, value):
    monkeypatch.setattr(instrument_labels, "tspl_job", lambda *args: value)


def bodies(sessions):
    return sorted((job.status, job.tspl) for job in jobs_and_audit(sessions)[0])


def printer(sessions):
    """What the agent gets when it returns: every label, in order."""
    from app.modules.warehouse.label_jobs import claim, report
    def run(now):
        printed = []
        while job := claim(SqlAlchemyWarehouseUnitOfWork(sessions), printer="TSC", host="Склад", now=now):
            printed.append(job.tspl)
            report(SqlAlchemyWarehouseUnitOfWork(sessions), job.id, ok=True, error="", now=now)
        return printed
    return run


def test_waiting_label_is_one_per_instrument_and_carries_the_newest_content(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    late = NOW + timedelta(minutes=10)   # the agent's last poll is 10 minutes old
    content(monkeypatch, b"OLD")
    with pytest.raises(instrument_labels.LabelAgentOffline):
        queue(sessions, item, late)      # the other callers still refuse
    first = queue(sessions, item, late, wait_for_printer=True)
    assert first["status"] == "waiting" and len(first["job_ids"]) == 1
    assert queue(sessions, item, late, wait_for_printer=True, press=True) == first   # the same label: nothing new
    assert [len(rows) for rows in jobs_and_audit(sessions)] == [1, 1]
    content(monkeypatch, b"NEW")   # another label is another job: the first one leaves the queue
    second = queue(sessions, item, late, wait_for_printer=True)
    assert second["job_ids"] != first["job_ids"] and bodies(sessions) == [("pending", b"NEW")]
    assert [event.details.get("removed_job_ids") for event in jobs_and_audit(sessions)[1]].count(first["job_ids"]) == 1


def test_waiting_label_taken_by_the_agent_is_not_rewritten(production_api, monkeypatch):
    """The row says what the agent was given: an outdated label in its hands is retired, never given new bytes."""
    from app.modules.warehouse.label_jobs import claim, report
    client, _ = production_api
    item, sessions = setup(client)
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)  # noqa: E731
    content(monkeypatch, b"OLD")
    first = queue(sessions, item, NOW, wait_for_printer=True)
    given = claim(warehouse(), printer="TSC", host="Склад", now=NOW)
    content(monkeypatch, b"NEW")
    second = queue(sessions, item, NOW + timedelta(seconds=5), wait_for_printer=True)
    assert second["job_ids"] != first["job_ids"]
    assert bodies(sessions) == [("pending", b"NEW"), ("taken", b"OLD")]
    # The agent is alive: its report is accepted, then the new label prints once.
    report(warehouse(), given.id, ok=True, error="", now=NOW + timedelta(seconds=6))
    assert printer(sessions)(NOW + timedelta(minutes=5)) == [b"NEW"]
    assert bodies(sessions) == [("printed", b"NEW"), ("printed", b"OLD")]


@pytest.mark.parametrize("withdrawn", [False, True])
def test_an_outdated_label_of_a_dead_agent_is_not_handed_out_again(production_api, monkeypatch, withdrawn):
    from app.modules.warehouse.label_jobs import LEASE, claim
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"OLD")
    queue(sessions, item, NOW, wait_for_printer=True)
    claim(SqlAlchemyWarehouseUnitOfWork(sessions), printer="TSC", host="Склад", now=NOW)   # …and the agent dies
    content(monkeypatch, b"NEW")
    soon = NOW + timedelta(seconds=30)
    if withdrawn:   # the new measurement was not recorded, or its label not drawn
        with sessions.begin() as session:
            instrument_labels.withdraw_instrument_labels_in(session, [UUID(item["id"])], soon)
    else:
        queue(sessions, item, soon, wait_for_printer=True)
    assert ("taken", b"OLD") in bodies(sessions)
    assert printer(sessions)(NOW + LEASE + timedelta(seconds=1)) == ([] if withdrawn else [b"NEW"])
    assert bodies(sessions) == ([] if withdrawn else [("printed", b"NEW")])


def test_registry_print_replaces_every_outdated_waiting_label(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"OLD")
    assert client.post(f"{BASE}/{item['id']}/label", json={"copies": 3}).status_code == 200
    content(monkeypatch, b"NEW")
    response = client.post(f"{BASE}/{item['id']}/label", json={"copies": 2})
    assert response.status_code == 200, response.text
    jobs, _ = jobs_and_audit(sessions)
    assert [job.tspl for job in jobs] == [b"NEW"] * 2
    assert {str(job.id) for job in jobs} == set(response.json()["job_ids"])


@pytest.mark.parametrize("returned", [False, True])
def test_a_label_queued_just_before_the_agent_died_never_prints_after_a_newer_one(production_api, monkeypatch, returned):
    """Review #1583: the agent died at 10:00, both sweeps still saw it «on line» — ГОДЕН and НЕ ГОДЕН waited together."""
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"PASS")
    queue(sessions, item, NOW + timedelta(seconds=60), wait_for_printer=True)
    content(monkeypatch, b"FAIL")
    queue(sessions, item, NOW + timedelta(seconds=110), wait_for_printer=True)
    assert bodies(sessions) == [("pending", b"FAIL")]
    later = NOW + timedelta(minutes=10)
    if returned:
        with sessions.begin() as session:
            session.get(LabelAgentRow, 1).last_seen = later
    queue(sessions, item, later, wait_for_printer=True, press=True)
    # On line the press is one more copy of the same label; off line the waiting one is enough.
    assert printer(sessions)(later) == [b"FAIL"] * (2 if returned else 1)


def test_a_press_while_the_label_prints_is_refused_and_an_expired_lease_waits_again(production_api, monkeypatch):
    from app.modules.warehouse.label_jobs import claim
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"PASS")
    queue(sessions, item, NOW, wait_for_printer=True)
    claim(SqlAlchemyWarehouseUnitOfWork(sessions), printer="TSC", host="Склад", now=NOW)   # …and the agent dies
    soon = NOW + timedelta(seconds=30)
    with pytest.raises(instrument_labels.LabelPrinting, match="уже печатается — подождите минуту"):
        queue(sessions, item, soon, wait_for_printer=True, press=True)
    assert bodies(sessions) == [("taken", b"PASS")]
    late = NOW + timedelta(minutes=5)   # the lease is over: the label waits again, one is enough
    queue(sessions, item, late, wait_for_printer=True, press=True)
    assert len(bodies(sessions)) == 1
    assert printer(sessions)(late) == [b"PASS"]


def test_an_instrument_label_older_than_twelve_hours_never_prints(production_api, monkeypatch):
    from app.modules.warehouse.label_jobs import WAITING_MAX, add_job, instrument_job_states
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"PASS")
    job = queue(sessions, item, NOW, wait_for_printer=True)["job_ids"][0]
    with sessions.begin() as session:   # other labels of the queue have no term
        add_job(session, tspl=b"SAMPLE", copies=1, kind="sample", lot_id=None, created_by="ОТК", now=NOW)
    edge = NOW + WAITING_MAX
    with sessions() as session:
        assert instrument_job_states(session, [job], edge) == {job: ("pending", None)}
        assert instrument_job_states(session, [job], edge + timedelta(seconds=1)) == {job: ("expired", None)}
    assert printer(sessions)(edge + timedelta(seconds=1)) == [b"SAMPLE"]
    assert bodies(sessions) == [("printed", b"SAMPLE")]


def test_a_new_print_of_a_waiting_label_starts_its_term_anew(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"PASS")
    queue(sessions, item, NOW, wait_for_printer=True)
    queue(sessions, item, NOW + timedelta(hours=11), wait_for_printer=True, press=True)
    assert printer(sessions)(NOW + timedelta(hours=20)) == [b"PASS"]


def test_withdrawn_labels_leave_the_queue_and_the_one_being_printed_may_finish(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    content(monkeypatch, b"PASS")
    first = queue(sessions, item, NOW, wait_for_printer=True)["job_ids"][0]
    queue(sessions, item, NOW, wait_for_printer=True)
    with sessions.begin() as session:
        job = session.get(LabelJobRow, UUID(first))
        job.status, job.taken_at, job.lease_until = "taken", NOW, NOW + timedelta(minutes=2)
    with sessions.begin() as session:
        instrument_labels.withdraw_instrument_labels_in(session, [UUID(item["id"])], NOW)
    assert bodies(sessions) == [("taken", b"PASS")]


def test_waiting_needs_a_registered_printer(production_api):
    client, _ = production_api
    item, sessions = setup(client, online=False)
    with pytest.raises(instrument_labels.LabelAgentOffline):
        queue(sessions, item, NOW, wait_for_printer=True)
    with sessions.begin() as session:
        session.add(LabelAgentRow(id=1, last_seen=NOW, host="Склад", printer=" "))
    with pytest.raises(instrument_labels.LabelAgentOffline):
        queue(sessions, item, NOW, wait_for_printer=True)
    assert jobs_and_audit(sessions) == ([], [])


def test_passport_uses_registry_auth_is_generated_without_db_write_and_handles_missing(production_api):
    from pypdf import PdfReader
    client, _ = production_api
    item, sessions = setup(client, online=False)
    _as({"production": "view"})
    response = client.get(f"{BASE}/{item['id']}/passport.pdf")
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)
    assert "N8B139" in text and "Замер не проведён" in text
    assert client.get(f"{BASE}/{uuid4()}/passport.pdf").status_code == 404
    _as({})
    assert client.get(f"{BASE}/{item['id']}/passport.pdf").status_code == 403
    assert jobs_and_audit(sessions) == ([], [])


def test_latest_attachment_recomputes_label_and_passport(production_api):
    import base64
    from dataclasses import replace
    from app.modules.production.infrastructure import ProductionInstrumentFileRow, SqlAlchemyInstrumentRepository
    from tests.production.test_instrument_passport import measured_file
    client, _ = production_api
    item, sessions = setup(client)
    def upload(file, offset):
        response = client.post(f"{BASE}/{item['id']}/files", json={"kind": "Прочее", "file_name": file.file_name,
            "content_base64": base64.b64encode(file.content).decode()})
        assert response.status_code == 200, response.text
        with sessions.begin() as session:
            row = session.get(ProductionInstrumentFileRow, UUID(response.json()["file"]["id"]))
            row.uploaded_at = NOW + timedelta(minutes=offset)
    def content():
        with sessions() as session:
            return instrument_labels._content(SqlAlchemyInstrumentRepository(session).get(UUID(item["id"])), session)
    assert content().value("parameters_line") == "Не измерен"
    upload(measured_file(stop=18), 1)
    assert content().value("range_line") == "Применять до 18 ГГц"
    before = client.get(f"{BASE}/{item['id']}/label.png").content
    upload(measured_file(stop=11), 2)
    assert content().value("range_line") == "Применять до 11 ГГц"
    assert before != client.get(f"{BASE}/{item['id']}/label.png").content
    upload(replace(measured_file(stop=6), file_name="unrelated.s2p"), 3)
    assert content().value("range_line") == "Применять до 11 ГГц"
    upload(replace(measured_file(), content=b"invalid"), 4)
    assert content().value("parameters_line") == "Не измерен"


def test_agent_announces_qr_link_configuration(production_api, monkeypatch):
    client, _ = production_api
    setup(client)
    monkeypatch.delenv("ERP_PUBLIC_BASE_URL", raising=False)
    assert client.get(f"{BASE}/label-agent").json()["qr_link_enabled"] is False
    monkeypatch.setenv("ERP_PUBLIC_BASE_URL", "https://erp.example.test")
    assert client.get(f"{BASE}/label-agent").json()["qr_link_enabled"] is False
    assert "Ключ публичного паспорта" in client.get(f"{BASE}/label-agent").json()["qr_warning"]
    monkeypatch.setenv("ERP_PASSPORT_SECRET", "test-only-passport-key-do-not-deploy-123456789")
    assert client.get(f"{BASE}/label-agent").json()["qr_link_enabled"] is True
    assert client.get(f"{BASE}/label-agent").json()["qr_warning"] == ""


def test_designer_samples_offer_the_card_printed_last_and_one_without_measurements(production_api):
    client, _ = production_api
    item, sessions = setup(client)
    assert client.post(f"{BASE}/{item['id']}/label", json={"copies": 1}).status_code == 200
    warehouse = lambda: SqlAlchemyWarehouseUnitOfWork(sessions)  # noqa: E731
    listing = instrument_labels._instrument_samples(warehouse, "")
    assert [(row["id"], row["group"], row["number"]) for row in listing if row["group"] == "recent"] == [
        (item["id"], "recent", "СИ.034")]
    assert any(row["group"] == "check" and "без замеров" in row["note"] for row in listing)
    assert instrument_labels._instrument_samples(warehouse, "PPM") == []
    content = instrument_labels._instrument_sample(warehouse, item["id"])
    assert content.kind == "instrument" and content.value("inventory_number") == "СИ.034"
    with pytest.raises(KeyError):
        instrument_labels._instrument_sample(warehouse, "x")


def test_a_real_СИ_sample_takes_production_rights_and_its_test_print_is_ОТК_only_and_journalled(production_api, monkeypatch):
    client, _ = production_api
    item, sessions = setup(client)
    monkeypatch.setattr(app.state, "warehouse_uow_factory", lambda: SqlAlchemyWarehouseUnitOfWork(sessions), raising=False)
    url = "/api/stock/labels/templates/instrument/58x30"
    _as({"warehouse": "edit"})  # the storekeeper: the warehouse only
    template = client.get("/api/stock/labels/templates/instrument")
    assert client.get("/api/stock/labels/templates/instrument/samples").status_code == 403
    body = {"template": template.json()["formats"]["58x30"]["template"], "sample": item["id"]}
    assert client.post(f"{url}/preview", json=body).status_code == 403
    refused = client.post(f"{url}/test", json={"sample": item["id"]})
    assert refused.status_code == 403 and "раздел" in refused.json()["detail"]
    assert client.post(f"{url}/test", json={}).status_code == 200, "the built-in sample stays the warehouse's"
    _as({"warehouse": "edit", "production": "view"})  # sees the cards, is not ОТК
    samples = client.get("/api/stock/labels/templates/instrument/samples")
    assert samples.status_code == 200 and samples.json()["test_print"] is False  # the designer starts on the built-in
    assert client.post(f"{url}/preview", json=body).status_code == 200
    assert client.post(f"{url}/test", json={"sample": item["id"]}).status_code == 403
    _as({"warehouse": "edit", "quality": "edit", "production": "view"})
    assert client.get("/api/stock/labels/templates/instrument/samples").json()["test_print"] is True
    done = client.post(f"{url}/test", json={"sample": item["id"]})
    assert done.status_code == 200, done.text
    with sessions() as session:
        [event] = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.instrument_label_test_printed")).all()
    assert event.aggregate_id == UUID(item["id"]) and event.details["number"] == "СИ.034"
    assert event.details["job_id"] == done.json()["job_id"]
