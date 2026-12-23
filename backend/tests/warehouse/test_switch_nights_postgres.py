"""Перевод стрелок не роняет задания, аренды и «на связи» (обзор #1636): 28.03.2027 в 03:01 и 31.10.2027 в 02:30 второго
прохода ничего живого не просрочено, а зависшее просрочено вовремя.

На SQLite — всегда, на PostgreSQL — с `ERP_TEST_POSTGRES_URL` (CI, `migrations-pg`): там сравнивает сама база и отдаёт время
в том же поясе, что и часы приложения, — как на проде."""

from datetime import timedelta
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — все таблицы, на которые смотрят внешние ключи
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.operations.background import PENDING_ALERT_AFTER, PendingTopic, assess
from app.modules.production.infrastructure import ProductionInstrumentRow
from app.modules.production.vna_session_infrastructure import COMMAND_TIMEOUT, VnaCommandRow, VnaSessionRepository, VnaSessionRow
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
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyOutboxRepository, create_schema, shop_zone_session
from app.workflows import equipment_setup_model, marking_labels, project_drawings_print, warehouse_stations
from tests.production.test_vna_failures_postgres import bench_session
from tests.shared.switch_nights import later, on_switch_nights
from tests.warehouse.test_marking_agent import _batch

PC, OTHER_PC, SCANNER, SERIAL, GODEX, MFP = "pc-1", "pc-2", "HP LaserJet WIA", "21109001", "Godex EZ2350i", "HP LaserJet"
ARINST = "arinst:1-2-3"
WORKER = Actor(id=uuid4(), name="Кладовщик", department="Склад")
SPARE = timedelta(seconds=30)
# Дочерние таблицы раньше родительских: тесты делят одну базу.
TOUCHED = (VnaCommandRow, VnaSessionRow, LabelJobRow, LabelAgentRow, MarkingBatchRow, PrinterCommandRow, MarkingBindingRow, MarkingProfileRow, DocumentPrintJobRow,
           ScanJobRow, ScanAgentInstallRow, vna_jobs.AgentVnaRow, VnaControlRow, VnaBindingRow, VnaIdentityRow, DeviceRow, PrinterRow,
           ScanAgentRow, EquipmentMachineRow, EquipmentUnitRow, EquipmentModelRow, ProductionInstrumentRow, IdentityUserRow,
           OutboxMessageRow, AuditEventRow)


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
    with factory.begin() as session:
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
def test_an_install_secret_lives_its_hour(sessions, uow, now):
    for after, accepted in ((scan_agents.INSTALL_TTL - SPARE, True), (scan_agents.INSTALL_TTL + SPARE, False)):
        secret, _expires = scan_agents.issue_install(uow(), created_by=uuid4(), created_by_name="Админ", now=now)
        assert allowed(lambda: scan_agents.redeem_install(uow(), secret, PC, later(now, after)), scan_agents.InstallRefused) is accepted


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


@on_switch_nights
def test_ages_counted_in_python_are_real(now):
    for age, late in ((PENDING_ALERT_AFTER - SPARE, False), (PENDING_ALERT_AFTER + SPARE, True)):
        topic, = assess({}, [PendingTopic("nights", 1, later(now, -age))], now).topics
        assert (topic.age, topic.status) == (age, "red" if late else "ok")
    for age, folds in ((FOLD_WINDOW - SPARE, True), (FOLD_WINDOW + SPARE, False)):
        revision = SimpleNamespace(kind="saved", closed=False, saved_by="Технолог", started_at=later(now, -age))
        assert HarnessRevision.takes_autosave(revision, "Технолог", now) is folds
