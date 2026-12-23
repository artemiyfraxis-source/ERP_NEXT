"""Перевод стрелок не роняет задания, аренды и «на связи» (обзор #1636): 28.03.2027 в 03:01 и 31.10.2027 в 02:30 второго
прохода ничего живого не просрочено, а зависшее просрочено вовремя.

На SQLite — всегда, на PostgreSQL — с `ERP_TEST_POSTGRES_URL` (CI, `migrations-pg`): там сравнивает сама база и отдаёт время
в том же поясе, что и часы приложения, — как на проде."""

from datetime import datetime, timedelta
from io import BytesIO
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

from pypdf import PdfWriter
import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — все таблицы, на которые смотрят внешние ключи
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.operations.background import PENDING_ALERT_AFTER, PendingTopic, assess
from app.modules.production import application as production, machine_history, machine_runs
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.vna_session_infrastructure import COMMAND_TIMEOUT, VnaCommandRow, VnaSessionRepository, VnaSessionRow
from app.modules.purchasing import upd_parse, upd_pdf
from app.modules.purchasing.infrastructure import DocumentFileRow, UpdDocumentRow
from app.modules.purchasing.upd_registry import UpdError
from app.modules.references.infrastructure import EquipmentMachineRow, EquipmentModelRow, EquipmentUnitRow
from app.modules.techcards.harness.schema import FOLD_WINDOW, HarnessRevision
from app.modules.warehouse import devices, document_print, label_jobs, plain_scans, print_scan_api, printer_commands
from app.modules.warehouse import scan_agents, scan_jobs, vna_jobs
from app.modules.warehouse.devices import DeviceRow, PrinterRow, VnaBindingRow, VnaControlRow, VnaIdentityRow
from app.modules.warehouse.document_print import DocumentPrintJobRow
from app.modules.warehouse.domain import WarehouseValidationError
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.modules.warehouse.label_jobs import LabelAgentRow, LabelJobRow
from app.modules.warehouse.marking_profiles import MarkingBatchRow, MarkingBindingRow, MarkingProfileRow
from app.modules.warehouse.printer_commands import PrinterCommandRow
from app.modules.warehouse.scan_agents import LIVE_FOR, ScanAgentInstallRow, ScanAgentRow
from app.modules.warehouse.scan_jobs import CLAIMED_TIMEOUT, PENDING_TIMEOUT, ScanJobClosed, ScanJobRow
from app.shared.clock import SHOP_TZ
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyOutboxRepository, create_schema, shop_zone_session
from app.workflows import (
    equipment_setup_model, instrument_labels, marking_labels, project_drawings_print, qc_items_api, warehouse_stations,
)
from tests.evidence_guards import evidence_unlocked
from tests.production.test_vna_failures_postgres import bench_session
from tests.shared.switch_nights import in_python, later, on_switch_nights
from tests.warehouse.test_marking_agent import _batch

PC, OTHER_PC, SCANNER, SERIAL, GODEX, MFP = "pc-1", "pc-2", "HP LaserJet WIA", "21109001", "Godex EZ2350i", "HP LaserJet"
ARINST = "arinst:1-2-3"
WORKER = Actor(id=uuid4(), name="Кладовщик", department="Склад")
SPARE = timedelta(seconds=30)
# Дочерние таблицы раньше родительских: тесты делят одну базу.
TOUCHED = (VnaCommandRow, VnaSessionRow, LabelJobRow, LabelAgentRow, MarkingBatchRow, PrinterCommandRow, MarkingBindingRow, MarkingProfileRow, DocumentPrintJobRow,
           ScanJobRow, ScanAgentInstallRow, vna_jobs.AgentVnaRow, VnaControlRow, VnaBindingRow, VnaIdentityRow, DeviceRow, PrinterRow,
           ScanAgentRow, EquipmentMachineRow, EquipmentUnitRow, EquipmentModelRow, ProductionInstrumentRow, IdentityUserRow,
           UpdDocumentRow, DocumentFileRow, OutboxMessageRow, AuditEventRow)


@pytest.fixture(scope="module")
def database():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        engine = create_engine("sqlite+pysqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
        create_schema(engine)
        yield engine
        engine.dispose()
        return
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Switch-night tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_nights_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000 -cidle_in_transaction_session_timeout=30000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    event.listen(engine, "connect", shop_zone_session, insert=True)
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield engine
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture
def sessions(database):
    factory = sessionmaker(database, expire_on_commit=False)
    yield factory
    with (factory.begin() as session, evidence_unlocked(session, AuditEventRow.__tablename__),
          evidence_unlocked(session, ScanAgentInstallRow.__tablename__)):
        for row in TOUCHED:
            session.execute(delete(row))


@pytest.fixture
def uow(sessions):
    return lambda: SqlAlchemyWarehouseUnitOfWork(sessions)


def pc(session, seen, machine=PC):
    """ПК с агентом: сканер, ВАЦ, Arinst, принтер маркировки и МФУ — всё сообщено в `seen`."""
    session.add(ScanAgentRow(machine_id=machine, pc_name=machine, version="2.14.0", legacy=False, first_seen=seen, last_seen=seen))
    session.flush()
    for kind, key in (("scan", SCANNER), ("s2vna", SERIAL), ("arinst", ARINST)):
        session.add(DeviceRow(machine_id=machine, kind=kind, device_id=key, name=key, present=True, last_seen=seen))
    for name, kind in ((GODEX, "gdi_png"), (MFP, "document")):
        session.add(PrinterRow(machine_id=machine, name=name, driver=name, port="USB001", kind=kind, present=True, last_seen=seen))
    session.add(vna_jobs.AgentVnaRow(machine_id=machine, name="S50180", ready=True, reported_at=seen))
    session.add(VnaControlRow(machine_id=machine, serial=SERIAL, source="s2vna", version=2, methods=[], ops=[], reported_at=seen,
                              identity_verified=True, control_ready=True))
    session.add(VnaControlRow(machine_id=machine, serial=ARINST, source="arinst", version=3, methods=[], ops=[], reported_at=seen,
                              identity_verified=True, control_ready=True, license_state="not_required", hardware_uid="1-2-3",
                              firmware="1.0", model="VNA-DL"))
    session.flush()


def machine(session):
    """Станок маркировки, к которому привязан принтер этого ПК."""
    model, unit = uuid4(), uuid4()
    session.add(EquipmentModelRow(id=model))
    session.flush()
    session.add(EquipmentUnitRow(id=unit, catalog="ob", model_id=model, ob_id=unit))
    session.add(EquipmentMachineRow(id=unit, tab="ob", equipment_model_id=model, display_text="ОБ.101", normalized_search="",
                                    source_sheet="БД.ОБ", sort_key="1", fields={"Инв. номер": "ОБ.101"}, mirror_key="",
                                    edited_in_erp=False))
    session.flush()
    session.add(MarkingBindingRow(equipment_id=unit, version=1, machine_id=PC, printer=GODEX))
    return unit


def allowed(action, refusal=ScanJobClosed):
    try:
        action()
    except refusal:
        return False
    return True


@on_switch_nights
@pytest.mark.parametrize("age,online", [(LIVE_FOR - SPARE, True), (LIVE_FOR + SPARE, False)], ids=("alive", "silent"))
def test_a_live_agent_stays_online_and_a_silent_one_does_not(sessions, uow, now, age, online):
    with sessions.begin() as session:
        pc(session, later(now, -age))
        session.add(VnaBindingRow(serial=SERIAL, machine_id=PC))
        unit = machine(session)
    with sessions() as session:
        seen = session.get(ScanAgentRow, PC).last_seen
        clock = warehouse_stations._Clock(session, now)
        shown = {
            "printer_online": devices.printer_online(session, PC, GODEX, now) is not None,
            "control_capability": allowed(lambda: devices.control_capability(session, PC, now, serial=SERIAL)),
            "document printer": document_print._printer(session, PC, MFP, now) is not None,
            "scan agent": [row.machine_id for row in scan_agents._live(session, now, legacy=False)] == [PC],
            "control_station": allowed(lambda: vna_jobs.control_station(session, SERIAL, now)),
            "station": clock.live(PC, True, seen),
            "setup connection": equipment_setup_model.connections(session, now)[unit]["live"],
            "label card": print_scan_api._fresh(seen, now),
            "drawings printer": project_drawings_print._fresh(seen, now),
        }
        session.rollback()
    shown |= {
        "scanner_agents": [item["id"] for item in devices.scanner_agents(uow(), now)] == [PC],
        "scanner is not offline": devices.offline_scanners(uow(), now) == [],
        "vna_agents": [item["id"] for item in devices.vna_agents(uow(), now, "s2vna", SERIAL)] == [PC],
        "vna_jobs.agents": [item["id"] for item in vna_jobs.agents(uow(), now)] == [PC],
        "plain scan": allowed(lambda: plain_scans.start(uow, machine_id=PC, scanner=SCANNER, color="color", dpi=300, append_to=None,
                                                       actor=WORKER, now=now), WarehouseValidationError),
        "marking printers": {item["name"]: item["online"] for item in marking_labels.machines(None, uow, now)["printers"]}
        == {GODEX: True, MFP: True},
    }
    assert [name for name, value in shown.items() if value is not online] == []


@on_switch_nights
@pytest.mark.parametrize("age,online", [(LIVE_FOR - SPARE, True), (LIVE_FOR + SPARE, False)], ids=("alive", "silent"))
def test_an_instrument_is_bound_and_moved_only_while_its_pc_reports_it(sessions, uow, now, age, online):
    card = uuid4()
    with sessions.begin() as session:
        pc(session, later(now, -age))
        pc(session, later(now, -age), OTHER_PC)
        session.add(VnaBindingRow(serial=SERIAL, machine_id=PC))
        session.add(ProductionInstrumentRow(id=card, version=1, inventory_number="СИ.900", name="ВАЦ", instrument_type="ВАЦ",
                                            kind="Принадлежность", category="ВО", status="Действует", serial_number="1"))
    assert allowed(lambda: devices.associate_vna(uow(), instrument_id=card, serial=ARINST, machine_id=PC, actor=WORKER, now=now)) is online
    assert allowed(lambda: devices.transfer_vna(uow(), serial=SERIAL, owner=PC, target=OTHER_PC, instrument_id=card, actor=WORKER,
                                                now=now, check_sessions=lambda _session: None)) is online


@on_switch_nights
@pytest.mark.parametrize("age,online", [(LIVE_FOR - SPARE, True), (LIVE_FOR + SPARE, False)], ids=("alive", "silent"))
def test_an_old_agent_reports_the_control_of_its_only_live_analyser(sessions, uow, now, age, online):
    with sessions.begin() as session:
        pc(session, later(now, -age))
        session.add(VnaBindingRow(serial=SERIAL, machine_id=PC))
    devices.control_heartbeat(uow(), PC, {"version": 2, "methods": [], "ops": []}, now)
    with sessions() as session:
        assert (session.get(VnaControlRow, (PC, SERIAL)) is not None) is online


@on_switch_nights
def test_scans_and_measurements_expire_only_when_they_really_hang(sessions, uow, now):
    jobs = {}
    with sessions.begin() as session:
        pc(session, now)
        for kind in ("scan", "vna"):
            for status, limit in (("pending", PENDING_TIMEOUT), ("claimed", CLAIMED_TIMEOUT)):
                for hung in (False, True):
                    since = later(now, -(limit + (SPARE if hung else -SPARE)))
                    row = ScanJobRow(id=uuid4(), status=status, requested_by="Кладовщик", created_at=since, target_machine_id=PC,
                                     claimed_at=since if status == "claimed" else None, kind=kind,
                                     target_scanner=SCANNER if kind == "scan" else None)
                    session.add(row)
                    jobs[row.id] = "failed" if hung else status
    assert {key: scan_jobs.get_job(uow(), key, now=now).status for key in jobs} == jobs


@on_switch_nights
def test_an_analyser_command_is_lost_only_after_its_timeout(sessions, now):
    """Потерянная команда уводит сеанс в восстановление (у Arinst — вместе с калибровкой)."""
    row_id, command_id = bench_session(sessions, answered=False)

    def claimed(age):
        with sessions.begin() as session:
            session.get(VnaCommandRow, command_id).claimed_at = later(now, -age)
        with sessions.begin() as session:
            repository = VnaSessionRepository(session)
            due = repository.expiry_due(now)
            repository.expire(now)
            return due, session.get(VnaCommandRow, command_id).status, repository.get(row_id).state == "recovery_required"
    assert claimed(COMMAND_TIMEOUT - SPARE) == (False, "claimed", False)
    assert claimed(COMMAND_TIMEOUT + SPARE) == (True, "uncertain", True)


def leased(sessions, row, key):
    """Аренда позже выдачи — по мнению самой базы, как в CHECK."""
    with sessions() as session:
        return session.scalar(select(row.lease_until > row.taken_at).where(row.id == key))


@on_switch_nights
def test_a_label_is_handed_out_for_its_whole_lease(sessions, uow, now):
    with sessions.begin() as session:
        key = label_jobs.add_job(session, tspl=b"PRINT 1,1", copies=1, kind="sample", lot_id=None, created_by="Склад", now=now)

    def take(after):
        job = label_jobs.claim(uow(), printer="TSC", host="Склад", now=later(now, after))
        return job and job.id
    assert take(timedelta(0)) == key and leased(sessions, LabelJobRow, key)
    assert take(label_jobs.LEASE - SPARE) is None                       # ещё у агента: второй раз не выдаётся
    assert take(label_jobs.LEASE + SPARE) == key                        # агент пропал: выдана снова


@on_switch_nights
@pytest.mark.parametrize("age,online", [(LIVE_FOR - SPARE, True), (LIVE_FOR + SPARE, False)], ids=("alive", "silent"))
def test_marking_goes_to_a_live_printer(sessions, uow, now, age, online):
    with sessions.begin() as session:
        pc(session, later(now, -age))
    _batch(sessions, now)
    assert (label_jobs.claim_marking(uow(), machine_id=PC, token_id=uuid4(), now=now) is not None) is online


@on_switch_nights
@pytest.mark.parametrize("answers,status", [(label_jobs.LEASE - SPARE, "spooled"), (label_jobs.LEASE + SPARE, "unknown")],
                         ids=("in-time", "late"))
def test_a_marking_receipt_counts_until_the_lease_ends(sessions, uow, now, answers, status):
    with sessions.begin() as session:
        pc(session, now)
    _batch(sessions, now)
    token, at = uuid4(), later(now, answers)
    job = label_jobs.claim_marking(uow(), machine_id=PC, token_id=token, now=now)
    key = UUID(job["id"])
    assert leased(sessions, LabelJobRow, key)
    assert label_jobs.report_marking(uow(), key, machine_id=PC, token_id=token, attempt=job["attempt"], outcome="spooled",
                                     message="", spool_job_id=1, now=at) == status


@on_switch_nights
def test_marking_is_not_called_lost_while_the_agent_prints(sessions, uow, now):
    with sessions.begin() as session:
        pc(session, now)
    _batch(sessions, now)
    key = UUID(label_jobs.claim_marking(uow(), machine_id=PC, token_id=uuid4(), now=now)["id"])
    for after, status in ((label_jobs.LEASE - SPARE, "taken"), (label_jobs.LEASE + SPARE, "unknown")):
        with sessions.begin() as session:
            row = session.get(LabelJobRow, key)
            label_jobs.expire_marking(session, later(now, after))
            assert row.status == status


@on_switch_nights
def test_a_document_being_printed_is_not_called_lost(sessions, uow, now):
    token, key = uuid4(), uuid4()
    with sessions.begin() as session:
        pc(session, now)
        session.add(DocumentPrintJobRow(id=key, created_at=now, created_by="Склад", title="Паспорт", source="upload", pdf=b"%PDF",
                                        sha256="0" * 64, pages=1, copies=1, target_machine_id=PC, target_printer=MFP, status="pending"))
    status = lambda after: document_print.job(uow(), key, later(now, after))["status"]  # noqa: E731
    job = document_print.claim(uow(), machine_id=PC, token_id=token, printers=[MFP], now=now)
    assert job["id"] == str(key) and leased(sessions, DocumentPrintJobRow, key)
    assert status(document_print.LEASE - SPARE) == "taken"
    extended = document_print.extend(uow(), key, machine_id=PC, token_id=token, attempt=job["attempt"],
                                     now=later(now, document_print.LEASE - SPARE))
    assert extended == later(now, 2 * document_print.LEASE - SPARE) and leased(sessions, DocumentPrintJobRow, key)
    assert status(2 * document_print.LEASE - 2 * SPARE) == "taken"
    assert status(2 * document_print.LEASE) == "unknown"


@on_switch_nights
def test_drawings_of_one_press_are_queued_now_and_in_their_order(sessions, uow, now):
    """Отметка i-го листа — `now + i мкс`; без `fold` она уходила на час в прошлое."""
    with sessions.begin() as session:
        pc(session, now)
    page = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.write(page)
    document_print.enqueue_all(uow(), machine_id=PC, printer=MFP, parts=[(page.getvalue(), title, title, "0" * 64) for title in "АБВ"],
                               source="upload", copies=1, actor=WORKER, now=now, color=False)
    with sessions() as session:
        first, last = now, later(now, timedelta(microseconds=3))
        assert list(session.scalars(select(DocumentPrintJobRow.title).where(DocumentPrintJobRow.created_at.between(first, last))
                                    .order_by(DocumentPrintJobRow.created_at))) == ["А", "Б", "В"]


@on_switch_nights
def test_a_printer_command_waits_and_runs_its_whole_term(sessions, uow, now):
    keys = {}
    with sessions.begin() as session:
        pc(session, now)
        unit = machine(session)
        for hung in (True, False):
            row = PrinterCommandRow(id=uuid4(), machine_id=PC, printer=GODEX if not hung else MFP, equipment_id=unit, kind="clear",
                                    status="pending", reason="Буфер", requested_by=uuid4(),
                                    created_at=later(now, -(printer_commands.COMMAND_WAIT + (SPARE if hung else -SPARE))))
            session.add(row)
            keys[hung] = row.id

    def status(key):
        with sessions() as session:
            return session.get(PrinterCommandRow, key).status
    command = printer_commands.claim_command(uow(), machine_id=PC, token_id=uuid4(), now=now)
    assert command["id"] == str(keys[False]) and status(keys[True]) == "failed"
    assert leased(sessions, PrinterCommandRow, keys[False])
    for after, expected in ((printer_commands.COMMAND_LEASE - SPARE, "taken"), (printer_commands.COMMAND_LEASE + SPARE, "failed")):
        with sessions.begin() as session:
            printer_commands.expire_commands(session, later(now, after))
        assert status(keys[False]) == expected


@on_switch_nights
def test_an_install_secret_lives_its_minutes(sessions, uow, now):
    for after, accepted in ((scan_agents.INSTALL_TTL - SPARE, True), (scan_agents.INSTALL_TTL + SPARE, False)):
        secret, _expires = scan_agents.issue_install(uow(), created_by=uuid4(), created_by_name="Админ", pc_name="PC", now=now)
        assert allowed(lambda: scan_agents.redeem_install(uow(), secret, PC, "PC", later(now, after)), scan_agents.InstallRefused) is accepted


@on_switch_nights
def test_a_failed_message_is_retried_after_its_pause(sessions, now):
    key = uuid4()
    with sessions.begin() as session:
        session.add(OutboxMessageRow(id=key, topic="nights", idempotency_key=str(key), created_at=now, payload={}))
        session.flush()
        SqlAlchemyOutboxRepository(session).mark_failed(key, now, "нет связи")          # первая пауза — 2 с
    with sessions() as session:
        outbox = SqlAlchemyOutboxRepository(session)
        assert outbox.next_unpublished("nights", later(now, timedelta(seconds=1))) is None
        assert outbox.next_unpublished("nights", later(now, timedelta(seconds=3))).id == key


@in_python
def test_ages_counted_in_python_are_real(now):
    for age, late in ((PENDING_ALERT_AFTER - SPARE, False), (PENDING_ALERT_AFTER + SPARE, True)):
        topic, = assess({}, [PendingTopic("nights", 1, later(now, -age))], now).topics
        assert (topic.age, topic.status) == (age, "red" if late else "ok")
    for age, folds in ((FOLD_WINDOW - SPARE, True), (FOLD_WINDOW + SPARE, False)):
        revision = SimpleNamespace(kind="saved", closed=False, saved_by="Технолог", started_at=later(now, -age))
        assert HarnessRevision.takes_autosave(revision, "Технолог", now) is folds


@on_switch_nights
def test_a_device_unseen_for_a_day_leaves_the_screen(sessions, now):
    with sessions.begin() as session:
        pc(session, later(now, -(LIVE_FOR + SPARE)))                    # сам ПК не на связи
    with sessions() as session:
        for age, gone in ((warehouse_stations.STALE_AFTER - SPARE, False), (warehouse_stations.STALE_AFTER + SPARE, True)):
            row = session.get(ScanAgentRow, PC)
            row.last_seen = later(now, -age)
            session.flush()
            session.expire(row)
            clock = warehouse_stations._Clock(session, now)
            assert (clock.expired(row.last_seen), clock.gone(PC, True, row.last_seen)) == (gone, gone)
        session.rollback()


@on_switch_nights
def test_the_printer_of_instrument_labels_is_online_two_real_minutes(sessions, now):
    for age, online in ((instrument_labels.AGENT_TIMEOUT - SPARE, True), (instrument_labels.AGENT_TIMEOUT + SPARE, False)):
        with sessions.begin() as session:
            session.merge(LabelAgentRow(id=1, last_seen=later(now, -age), host="Склад", printer="TSC"))
        with sessions() as session:
            assert instrument_labels.label_agent_in(session, now)["online"] is online


@on_switch_nights
@pytest.mark.parametrize("silent,stuck", [(marking_labels.STUCK_AFTER - SPARE, False), (marking_labels.STUCK_AFTER + SPARE, True)],
                         ids=("prints", "waits"))
def test_the_printer_waits_hint_counts_real_minutes(sessions, now, silent, stuck):
    with sessions.begin() as session:
        pc(session, now)
    batch = _batch(sessions, now)
    at = later(now, -silent)
    with sessions.begin() as session:
        for job in session.scalars(select(LabelJobRow).where(LabelJobRow.batch_id == batch)):
            state = {"print_state": "printed", "print_state_at": at.isoformat()} if job.sequence == 1 else {}
            job.status, job.taken_at, job.finished_at = "spooled", at, at
            job.attempt, job.claim_token_id, job.receipt = str(uuid4()), uuid4(), {"tracked": True, **state}
    with sessions() as session:
        assert marking_labels.batch_view(session.get(MarkingBatchRow, batch), session, now)["stuck"] is stuck


@on_switch_nights
def test_a_reading_of_an_upd_may_be_restarted_when_it_really_hangs(sessions, now):
    for age, restarted in ((upd_pdf.STALE_CLAIM - SPARE, False), (upd_pdf.STALE_CLAIM + SPARE, True)):
        key, file = str(uuid4()), uuid4()
        with sessions.begin() as session:
            session.add(DocumentFileRow(id=file, sha256=(uuid4().hex * 2), file_name="УПД.pdf", size=1, content=b"%", created_at=now))
            session.flush()
            session.add(UpdDocumentRow(id=key, origin=upd_pdf.ORIGIN, file_name="УПД.pdf", file_id=file, status=upd_parse.PARSING,
                                       synced_at=later(now, -age), created_at=now))
        with sessions() as session:
            work = SimpleNamespace(session=session, audit=SimpleNamespace(add=lambda _event: None))
            assert allowed(lambda: upd_pdf.queue_parse(work, key, WORKER, now), UpdError) is restarted


@on_switch_nights
def test_finished_jobs_are_kept_thirty_real_days(sessions, uow, now):
    def rows(age):
        at = later(now, -(label_jobs.KEEP_FINISHED + age))
        done = dict(created_at=at, taken_at=at, finished_at=at)
        return (LabelJobRow(id=uuid4(), created_by="Склад", kind="sample", copies=1, tspl=b"PRINT 1,1", status="printed", **done),
                DocumentPrintJobRow(id=uuid4(), created_by="Склад", title="Паспорт", source="upload", pdf=b"%PDF", sha256="0" * 64,
                                    pages=1, copies=1, target_machine_id=PC, target_printer=MFP, status="spooled",
                                    attempt=str(uuid4()), claim_token_id=uuid4(), **done),
                ScanJobRow(id=uuid4(), status="failed", requested_by="Кладовщик", created_at=at, claimed_at=at, finished_at=at,
                           target_machine_id=PC, target_scanner=SCANNER, error="Сканер не ответил"))
    with sessions.begin() as session:
        pc(session, now)
        kept, old = rows(-SPARE), rows(SPARE)
        session.add_all((*kept, *old))
    assert label_jobs.KEEP_FINISHED == document_print.KEEP_FINISHED == scan_jobs.KEEP_FINISHED
    label_jobs.claim(uow(), printer="TSC", host="Склад", now=now)
    document_print.claim(uow(), machine_id=PC, token_id=uuid4(), printers=[MFP], now=now)
    scan_jobs.claim(uow(), now=now, machine_id=PC)
    with sessions() as session:
        assert [session.get(type(row), row.id) is not None for row in (*kept, *old)] == [True] * 3 + [False] * 3


@in_python
def test_the_month_windows_of_the_plan_and_of_the_qc_board_are_thirty_real_days(now):
    asked = []
    work = SimpleNamespace(production=SimpleNamespace(
        planned=lambda since: asked.append(since) or [], lock_projects=lambda _ids, *, projects, planned_since: asked.append(planned_since)))
    production._live_tasks(work, now)
    production.lock_reflow_projects(work, [], now)

    class Asked(Exception):
        pass

    class Board:
        qc_reviews = SimpleNamespace(queue_boxes=lambda: [])

        def __enter__(self):
            def board(since):
                asked.append(since)
                raise Asked
            self.qc_reviews.board = board
            return self

        def __exit__(self, *_error):
            return False
    with pytest.raises(Asked):
        qc_items_api.qc_board(None, now, Board, None)
    assert asked == [later(now, -timedelta(days=30))] * 3 and {moment.utcoffset() for moment in asked} == {
        later(now, -timedelta(days=30)).utcoffset()}


# --- ОБ.019: снимок станка и строки его истории сравниваются как моменты --------------------------------------------------

SECOND_PASS = datetime(2027, 10, 31, 2, 0, 5, tzinfo=SHOP_TZ, fold=1)      # запись взята в 02:59:55 первого прохода
WEEKDAY = datetime(2026, 12, 22, 10, tzinfo=SHOP_TZ)


@pytest.mark.parametrize("now", (WEEKDAY, SECOND_PASS), ids=("weekday", "second-pass"))
@pytest.mark.parametrize("reported,settled", [(timedelta(seconds=3), True), (timedelta(seconds=9, milliseconds=500), False)],
                         ids=("after-the-write", "before-the-write"))
def test_a_counter_check_takes_the_snapshot_that_came_after_the_write(now, reported, settled):
    taken = timedelta(seconds=9) if not settled else timedelta(seconds=10)
    snapshot = SimpleNamespace(reported_at=later(now, -reported), link_state="ok", registers={"649": 7, "650": 0})
    session = SimpleNamespace(get=lambda *_key: snapshot, flush=lambda: None, refresh=lambda *_row, **_lock: None)
    row = SimpleNamespace(equipment_id=uuid4(), status="done", taken_at=later(now, -taken), finished_at=later(now, -timedelta(seconds=2)),
                          payload={"run": {"kind": "cutting", "counter": 7}})
    assert (machine_runs.verified(session, row, now) is not None) is settled
    assert row.payload["run"]["check"] == ("ok" if settled else "pending")


@pytest.mark.parametrize("now", (WEEKDAY, SECOND_PASS), ids=("weekday", "second-pass"))
@pytest.mark.parametrize("before,kept", [(timedelta(seconds=10), False), (-timedelta(seconds=10), True)], ids=("later", "clock-stepped-back"))
def test_a_history_row_keeps_its_own_moment_unless_the_clock_stepped_back(monkeypatch, now, before, kept):
    last = SimpleNamespace(recorded_at=later(now, -before))
    written = []
    session = SimpleNamespace(scalar=lambda _query: last, add=written.append, flush=lambda: None,
                              get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="sqlite")))
    monkeypatch.setattr(machine_history, "open_run", lambda *_run: (None, None, ""))
    monkeypatch.setattr(machine_history, "_reason", lambda *_row: "counter")
    machine_history._record(session, SimpleNamespace(equipment_id=uuid4()), {649: 7, 650: 0, 766: 102}, "boot", 2, now, str)
    assert written[0].recorded_at == (last.recorded_at if kept else now)
    assert written[0].recorded_at.utcoffset() == (last.recorded_at if kept else now).utcoffset()
