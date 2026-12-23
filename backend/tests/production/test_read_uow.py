"""Read-only production unit of work (T1). Prod 23.11: every production UoW — GETs too — took one global
pg_advisory_xact_lock («production-resources») until it closed; a nested UoW waited for its own outer lock and the pool
drained for 8 minutes. #1040 removed the nesting; this slice takes reads off the lock entirely.

The PostgreSQL side (READ ONLY snapshot, no advisory lock, a read inside a writer) is
tests/production/test_read_uow_postgres.py."""

from __future__ import annotations

import base64
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import (
    build_fulfillment_uow_factory, build_procurement_uow_factory, build_production_read_uow_factory,
    build_references_uow_factory, build_shipping_uow_factory, build_techcards_uow_factory, build_uow_factory,
)
from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import baseline_api, plan_api
from app.modules.production.api import production_read_uow_factory, production_uow_factory
from app.modules.production.norm_fact import STATS_SINCE
from app.modules.production.infrastructure import (
    ProductionTaskRow, ReadOnlyProductionUnitOfWork, SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork,
)
from app.shared.clock import shop_now, shop_today
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor
from tests.production.test_api import launch_from_card

WRITER_DEPENDENCIES = {production_uow_factory, baseline_api.production_factory, plan_api.production_factory}

# GETs that write and therefore stay on the writing unit of work — each with the reason.
WRITES_ON_READ = {
    "/api/production/my/tasks/{task_id}/operations/{operation_id}/etk":
        "issue_mark_serials: открытие ЭТК выдаёт номера изделий для надписей меток (запись в той же транзакции)",
}

# POSTs that only read, because the question does not fit into a query string: (method, path) → the reason. The sweep below asks
# each in earnest (`_sweep_post`).
READS_BY_POST = {
    ("POST", "/api/production/vna-bench/plan"):
        "план до сеанса ВАЦ: изделие и поля, с которыми откроют сеанс, — тело запроса, как у плана внутри сеанса",
}

# GETs on the writing unit of work nobody has reviewed yet. This list only shrinks: switch a GET to
# production_read_uow_factory (after checking it and its helpers never write/flush/lock) and delete its line,
# or move it to WRITES_ON_READ with the reason. A NEW GET may not land here — it must choose.
NOT_YET_SWITCHED = {
    "/api/production/cutting-groups/{group_id}",  # cutting_api.group_detail
    "/api/production/cutting-groups",  # cutting_api.groups
    "/api/production/cutting-queue/machines",  # cutting_api.queue_machines
    "/api/production/cutting-queue",  # cutting_api.queue_rows
    "/api/production/machine-queue",  # machine_queue_api.queue
    "/api/production/instruments/{instrument_id}/matings",  # mating_api.get_matings
    "/api/production/instruments/{instrument_id}/vna-checks",  # vna_check_api.get_vna_checks
    "/api/production/vna-checks/by-serial/{serial}",  # vna_check_api.get_vna_checks_by_serial
    "/api/production/qc/tasks/{task_id}/batch-passport",  # workflows/batch_passport
    "/api/production/qc/tasks/{task_id}/batch-passport.pdf",  # workflows/batch_passport
    "/api/production/passports/project",  # workflows/coax_passports_api
    "/api/production/passports",  # workflows/coax_passports_api
    "/api/production/vswr/tasks",  # workflows/coax_vswr_api
    "/api/production/vswr/measurements/{measurement_id}/files/{end}",  # workflows/coax_vswr_api
    "/api/production/vswr/measurements/{measurement_id}/file",  # workflows/coax_vswr_api
    "/api/production/vswr/tasks/{task_id}/serials/{position}",  # workflows/coax_vswr_api
    "/api/production/vswr/tasks/{task_id}/serials/{position}/passport",  # workflows/coax_vswr_api
    "/api/production/vswr/tasks/{task_id}/serials/{position}/passport.pdf",  # workflows/coax_vswr_api
    "/api/production/vswr/tasks/{task_id}",  # workflows/coax_vswr_api
    "/api/production/setup-model/{inventory}",  # workflows/equipment_setup_model
    "/api/production/setup-model",  # workflows/equipment_setup_model
    "/api/production/my/tasks/{task_id}/operations/{operation_id}/etk/units",  # workflows/etk_setup_units
    "/api/techcards/projects/{card_id}/setup-units",  # workflows/etk_setup_units
    "/api/production/instruments/{instrument_id}/concession",  # workflows/instrument_concessions_api
    "/api/production/instruments/label-agent",  # workflows/instrument_labels
    "/api/production/instruments/{instrument_id}/label.png",  # workflows/instrument_labels
    "/api/production/instruments/{instrument_id}/passport.pdf",  # workflows/instrument_labels
    "/api/production/machines/runs/cutting/{group_id}",  # workflows/machine_runs_api
    "/api/production/machines/card/{inventory}/run",  # workflows/machine_runs_api
    "/api/production/machine-speed",  # workflows/machine_speed_api
    "/api/production/machine-speed/runs",  # workflows/machine_speed_api
    "/api/production/machines/card/{inventory}/control",  # workflows/machine_writes_api
    "/api/production/machines/card/{inventory}/transfer",  # workflows/machine_writes_api
    "/api/production/machines/{equipment_id}",  # workflows/machines_api
    "/api/production/machines/card/{inventory}",  # workflows/machines_api
    "/api/production/machines",  # workflows/machines_api
    "/api/production/manual-jobs/{job_id}/material",  # workflows/manual_job_stock
    "/api/production/manual-jobs/options",  # workflows/manual_jobs_api
    "/api/production/marking/batches/{batch_id}",  # workflows/marking_labels
    "/api/production/marking/machines",  # workflows/marking_labels
    "/api/production/marking/machines/{equipment_id}/printer/command",  # workflows/marking_labels
    "/api/production/marking/progress",  # workflows/marking_labels
    "/api/production/marking/outside",  # workflows/marking_outside_api
    "/api/production/launch-ready",  # workflows/production_launch_ready_api
    "/api/production/registry",  # workflows/production_registry_api
    "/api/production/registry/kb",  # workflows/production_registry_api
    "/api/production/workload",  # workflows/production_workload_api
    "/api/production/qc/board",  # workflows/qc_items_api
    "/api/production/qc/items/{serial_id}",  # workflows/qc_items_api
    "/api/production/qc/scan",  # workflows/qc_items_api
    "/api/production/qc/tasks/{task_id}",  # workflows/qc_items_api
    "/api/production/qc/tasks/{task_id}/vna-session",  # workflows/qc_items_api
    "/api/production/qc/plan/{task_id}",  # workflows/qc_plan_api
    "/api/production/instruments/{kit_id}/standards/{standard_id}/revisions/{revision_id}/file",  # workflows/rf_kit_standards_api
    "/api/production/instruments/{kit_id}/standards",  # workflows/rf_kit_standards_api
    "/api/production/instruments/{kit_id}/standards/manifest",  # workflows/rf_kit_standards_api
    "/api/shipping/forecast",  # workflows/shipping_forecast_api
    "/api/production/my/tasks/{task_id}/operations/{operation_id}/etk/machine-actions",  # workflows/task_machine_actions
    "/api/stock/vna/sessions/{session_id}/deembed/{file_sha256}",  # workflows/vna_measurement_api
    "/api/production/vna-sessions/{session_id}/artifacts/{artifact_id}",  # workflows/vna_measurement_api
    "/api/production/vna-sessions/{session_id}",  # workflows/vna_measurement_api
    "/api/production/vna-plan",  # workflows/vna_plan_api
    "/api/production/vna-bench/screens/{screen_id}",  # workflows/vna_screens_api
    "/api/production/vna-bench/screens",  # workflows/vna_screens_api
}

MASTER = UUID("10000000-0000-0000-0000-000000000001")
OPERATOR = UUID("10000000-0000-0000-0000-000000000002")
NOW = datetime(2026, 9, 22, 9, 0)


def api_routes(routes=None):
    """Every APIRoute of the app, through included routers."""
    for route in app.routes if routes is None else routes:
        if isinstance(route, APIRoute):
            yield route
        elif hasattr(route, "original_router"):
            yield from api_routes(route.original_router.routes)


def dependency_calls(dependant):
    for sub in dependant.dependencies:
        yield sub.call
        yield from dependency_calls(sub)


def read_routes() -> list[APIRoute]:
    return [route for route in api_routes() if production_read_uow_factory in set(dependency_calls(route.dependant))]


# --- the unit of work itself -------------------------------------------------------------------------------------


class RecordingResources:
    """Stands in for production resources: records lock acquisition instead of taking it."""

    acquired = 0

    def __init__(self, session):
        self.session = session

    def acquire(self):
        RecordingResources.acquired += 1

    def record_task(self, task):
        pass

    def record_session(self, work):
        pass

    def flush(self):
        pass


@pytest.fixture()
def memory_sessions():
    # One shared connection (StaticPool): proves the connection leaves the read UoW writable again.
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    statements: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, statement, *_rest: statements.append(statement))
    yield sessionmaker(bind=engine, expire_on_commit=False, class_=Session), statements
    engine.dispose()


def test_read_uow_never_takes_the_resource_lock_nor_begin_immediate(memory_sessions):
    sessions, statements = memory_sessions
    RecordingResources.acquired = 0
    with SqlAlchemyProductionUnitOfWork(sessions, RecordingResources):
        pass
    assert RecordingResources.acquired == 1 and "BEGIN IMMEDIATE" in statements  # the writer does (sanity)

    statements.clear()
    with SqlAlchemyProductionReadUnitOfWork(sessions, RecordingResources) as uow:
        assert list(uow.production.list(10)) == []
        assert uow.resources is not None  # describing assignments still works, without the lock
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.session.execute(text("SELECT pg_advisory_xact_lock(1)"))  # refused before reaching any database
    assert RecordingResources.acquired == 1
    assert not [item for item in statements if "IMMEDIATE" in item.upper() or "pg_advisory" in item]
    assert "PRAGMA query_only = 1" in statements


def test_read_uow_refuses_commit_flush_writes_and_row_locks(memory_sessions):
    sessions, _statements = memory_sessions
    with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.commit()
        assert uow.session.execute(text("PRAGMA query_only")).scalar() == 1
        with pytest.raises(OperationalError, match="readonly"):
            uow.session.execute(text("INSERT INTO production_sequences (name, value) VALUES ('t', 1)"))
    with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.session.scalars(select(ProductionTaskRow).with_for_update()).all()
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.session.get(ProductionTaskRow, UUID(int=1), with_for_update=True)
    with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
        uow.session.add(IdentityUserRow(id=UUID(int=7), login="x", email="x@example.test", name="X", department="",
                                        role="staff", site="ЦАР", active=True))
        with pytest.raises(ReadOnlyProductionUnitOfWork):
            uow.session.flush()
    with pytest.raises(RuntimeError, match="boom"):  # an exception inside still rolls back and closes
        with SqlAlchemyProductionReadUnitOfWork(sessions) as uow:
            raise RuntimeError("boom")
    assert uow.session.get_transaction() is None

    # The pooled connection is writable again for the next (writing) user.
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        assert uow.session.execute(text("PRAGMA query_only")).scalar() == 0
        uow.session.add(IdentityUserRow(id=UUID(int=8), login="y", email="y@example.test", name="Y", department="",
                                        role="staff", site="ЦАР", active=True))
        uow.commit()


def test_a_read_inside_a_writing_uow_on_the_same_thread_does_not_wait(tmp_path):
    """Prod 23.11 shape: an outer writer holds the production write lock, an inner read on the same thread must not
    queue behind it (SQLite: the writer's BEGIN IMMEDIATE; PostgreSQL: see the _postgres twin)."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'nested.db'}",
                           connect_args={"check_same_thread": False, "timeout": 1})
    try:
        create_schema(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        with SqlAlchemyProductionUnitOfWork(sessions, RecordingResources) as writer:
            writer.session.add(IdentityUserRow(id=UUID(int=9), login="w", email="w@example.test", name="W",
                                               department="", role="staff", site="ЦАР", active=True))
            writer.session.flush()
            with SqlAlchemyProductionReadUnitOfWork(sessions) as reader:
                assert [item.name for item in reader.operators.list()] == []  # the writer's row is not committed
            writer.commit()
        with SqlAlchemyProductionReadUnitOfWork(sessions) as reader:
            assert reader.session.get(IdentityUserRow, UUID(int=9)) is not None
    finally:
        engine.dispose()


# --- routes ------------------------------------------------------------------------------------------------------


def test_only_gets_use_the_read_dependency():
    routes = read_routes()
    assert len(routes) >= 30
    asked = {(method, route.path) for route in routes for method in route.methods - {"GET", "HEAD"}}
    assert not asked - set(READS_BY_POST), f"Пишущий маршрут на production_read_uow_factory: {sorted(asked - set(READS_BY_POST))}"
    assert set(READS_BY_POST) <= asked, "Уже не на читающей единице работы — уберите из READS_BY_POST"


def test_every_get_on_the_writing_unit_of_work_is_accounted_for():
    on_writer = {route.path for route in api_routes()
                 if "GET" in route.methods and set(dependency_calls(route.dependant)) & WRITER_DEPENDENCIES}
    assert not set(WRITES_ON_READ) & NOT_YET_SWITCHED
    unexplained = on_writer - set(WRITES_ON_READ) - NOT_YET_SWITCHED
    assert not unexplained, (
        "Новый GET на пишущей единице работы производства: переведите его на production_read_uow_factory "
        f"или внесите в WRITES_ON_READ с причиной: {sorted(unexplained)}")
    stale = (set(WRITES_ON_READ) | NOT_YET_SWITCHED) - on_writer
    assert not stale, f"Уже не на пишущей единице работы — уберите из списков: {sorted(stale)}"



# --- every switched GET on seeded data, read-only ----------------------------------------------------------------


class ProbedReadUnitOfWork(SqlAlchemyProductionReadUnitOfWork):
    """Counts entries and proves the database itself refuses writes for the whole unit of work."""

    entered = 0

    def __enter__(self):
        result = super().__enter__()
        if self.session.get_bind().dialect.name == "postgresql":
            assert self.session.execute(text("SELECT current_setting('transaction_read_only')")).scalar() == "on"
            assert self.session.execute(text("SELECT current_setting('transaction_isolation')")).scalar() == "repeatable read"
        else:
            assert self.session.execute(text("PRAGMA query_only")).scalar() == 1
        ProbedReadUnitOfWork.entered += 1
        return result


def _as(user_id, roles, permissions):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=user_id, name="Мастер" if user_id == MASTER else "Оператор", department="Производство"),
        email="reader@example.test", roles=frozenset(roles), permissions=permissions)


@contextmanager
def seeded_app(engine, resources=None):
    """Wire the app to `engine` and seed it through the writing API: a launched task with a submitted box, an
    instrument with a file. Yields (client, ids); restores the app state afterwards."""
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with sessions() as session:
        session.add_all([
            IdentityUserRow(id=MASTER, login="master", email="master@example.test", name="Мастер", department="Производство",
                            role="master", site="ЦАР", active=True, site_master=True),
            IdentityUserRow(id=OPERATOR, login="operator", email="operator@example.test", name="Оператор",
                            department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True),
        ])
        session.commit()
    database_errors: list[str] = []  # a 409 hides the database's reason: keep it for the assertion message
    event.listen(engine, "handle_error", lambda context: database_errors.append(str(context.original_exception)[:500]))
    saved = dict(app.state._state)
    app.state.production_uow_factory = lambda: SqlAlchemyProductionUnitOfWork(sessions)
    app.state.production_read_uow_factory = lambda: ProbedReadUnitOfWork(sessions, resources)
    app.state.techcards_uow_factory = build_techcards_uow_factory(engine)
    app.state.fulfillment_uow_factory = build_fulfillment_uow_factory(engine)
    app.state.shipping_uow_factory = build_shipping_uow_factory(engine)
    app.state.uow_factory = build_uow_factory(engine)
    app.state.procurement_uow_factory = build_procurement_uow_factory(engine)
    app.state.references_uow_factory = build_references_uow_factory(engine)
    app.dependency_overrides[shop_now] = lambda: NOW
    app.dependency_overrides[shop_today] = lambda: NOW.date()
    client = TestClient(app)
    try:
        _as(MASTER, {"foreman"}, {"production": "edit", "myops": "edit", "quality": "edit"})
        # One operation: a chain's operation inputs are flushed before their operations under create_all on
        # PostgreSQL (non-deferred FK) — a schema-building artefact of tests, not what these GETs are about.
        launched = launch_from_card(client, "read-uow-seed", "591K.3", "КБ-1", 10,
                                    [("", "Подготовка", 60, 120)])
        assert launched.status_code == 200, (launched.text, database_errors)
        task = launched.json()["task"]
        for operation in task["operations"]:
            response = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/assign",
                                   json={"version": task["version"], "operator_ids": [str(OPERATOR)]})
            assert response.status_code == 200, response.text
            task = response.json()["task"]
        _as(OPERATOR, {"operator"}, {"myops": "edit"})
        first = task["operations"][0]["id"]
        started = client.post(f"/api/production/tasks/{task['id']}/operations/{first}/work/start", json={"inputs": []})
        assert started.status_code == 200, started.text
        submitted = client.post(f"/api/production/work/{started.json()['session']['id']}/submit",
                                json={"good_quantity": "10"})
        assert submitted.status_code == 200, submitted.text
        _as(MASTER, {"foreman"}, {"production": "edit", "quality": "edit"})
        instrument = client.post("/api/production/instruments", json={
            "inventory_number": "СИ.001", "name": "Тестер", "instrument_type": "Тестер",
            "status": "Поверка не подтверждена"})
        assert instrument.status_code == 200, instrument.text
        instrument = instrument.json()["instrument"]
        file = client.post(f"/api/production/instruments/{instrument['id']}/files", json={
            "kind": "Паспорт", "file_name": "паспорт.pdf", "content_base64": base64.b64encode(b"%PDF-1.7\n").decode()})
        assert file.status_code == 200, file.text
        yield client, {
            "sessions": sessions, "task_id": task["id"], "operation_id": task["operations"][0]["id"], "box_id": submitted.json()["box"]["id"],
            "instrument_id": instrument["id"], "file_id": file.json()["file"]["id"], "operation_key": "1",
            "session_id": str(UUID(int=99)), "item_id": "none",  # the bench passport of a session that does not exist: 404
            "group_id": str(UUID(int=98)),  # cutting group assign-options of a group that does not exist: 404
            "serial_id": str(UUID(int=97)),  # ОТК defect catalogue of an item that does not exist: 404
            "inventory": "ОБ.404",  # setup-model ETK read of a machine that does not exist: 404
            "inspection_id": str(UUID(int=94)),  # box-reject pieces of a reject that does not exist: 404
        }
    finally:
        app.dependency_overrides.pop(authenticated_principal, None)
        app.dependency_overrides.pop(shop_now, None)
        app.dependency_overrides.pop(shop_today, None)
        app.state._state.clear()
        app.state._state.update(saved)


# GETs that call production_read_uow_factory(request) themselves instead of through Depends.
DIRECT_READS = {"/api/production/plan/kb-progress"}

# Required query parameters of switched GETs; a new required parameter fails the sweep until it is named here.
PERIOD = {"date_from": "2026-09-01", "date_to": "2026-09-30"}
# Statistics skip the trial period before STATS_SINCE without opening a unit of work: ask past it.
COUNTED = {"date_from": STATS_SINCE.date().isoformat(), "date_to": (STATS_SINCE + timedelta(days=30)).date().isoformat()}
QUERY = {
    "/api/production/traceability": {"q": "591K.3"},
    "/api/production/work-time": COUNTED,
    "/api/production/work-time/summary": COUNTED,
    "/api/production/downtime/report": COUNTED,
    "/api/production/norm-fact": COUNTED,
    "/api/production/machine-load": PERIOD,
    "/api/production/plan/stage-preview": {"project": "591K.3", "value": "Готово", "kb": "КБ-1"},
    "/api/production/plan/kb-progress": {"project": "591K.3", "kb": "КБ-1"},
    "/api/production/setup-model/{inventory}/etk": {"task_id": str(UUID(int=96)), "operation_id": str(UUID(int=95))},
}


def _required_query(route: APIRoute) -> set[str]:
    def walk(dependant):
        yield from dependant.query_params
        for sub in dependant.dependencies:
            yield from walk(sub)
    return {field.alias for field in walk(route.dependant) if field.field_info.is_required()}


def sweep_switched_gets(client, ids) -> list[str]:
    """Call every switched GET; the writing production UoW is unplugged, so a switched GET that still needs it fails."""
    def no_writer():
        raise AssertionError("Переведённый GET открыл пишущую единицу работы производства")

    app.state.production_uow_factory = no_writer
    direct = [route for route in api_routes() if route.path in DIRECT_READS and "GET" in route.methods]
    assert len(direct) == len(DIRECT_READS)
    swept = []
    # The plan screen degrades a failing source to an empty column (_safe_read): a refused write there would only log.
    swallowed: list[logging.LogRecord] = []
    handler = logging.Handler(logging.WARNING)
    handler.emit = swallowed.append
    logging.getLogger(plan_api.logger.name).addHandler(handler)
    try:
        for route in sorted(read_routes() + direct, key=lambda item: item.path):
            swept.append(_sweep_one(client, ids, route))
    finally:
        logging.getLogger(plan_api.logger.name).removeHandler(handler)
    assert not swallowed, [(record.getMessage(), record.exc_info and record.exc_info[1]) for record in swallowed]
    assert len(swept) >= 30
    return swept


def _row_counts(sessions) -> dict[str, int]:
    with sessions() as session:
        return {table: session.scalar(text(f'SELECT count(*) FROM "{table}"'))
                for table in inspect(session.connection()).get_table_names()}


def _bench_to_plan_on(sessions, patch) -> list[dict]:
    """The bench of the VNA as an accepted plan reads it: the station with its PC alive, the adapters with their files, a КБ whose
    ЭТК and references are known (they come from other modules, so they are given). → a СИ and a КБ to ask for."""
    from app.modules.production.infrastructure import ProductionInstrumentRow
    from app.modules.production.rf_infrastructure import RfRepository
    from app.modules.production.rf_interfaces import RfDetails
    from app.modules.warehouse.devices import DeviceRow, VnaBindingRow, VnaControlRow
    from app.modules.warehouse.scan_agents import ScanAgentRow
    from tests.warehouse.test_vna_jobs import NAME, S2_INSTRUMENT
    from tests.workflows.test_vna_bench_api import ACM_SERIAL, OPS, SERIAL, port
    from tests.workflows.test_vna_bench_api_more import _real_plan_setup, _thru_file

    vna, ids = UUID(S2_INSTRUMENT), dict(acm=uuid4(), cable1=uuid4(), cable2=uuid4())
    with sessions() as session:
        session.add(ProductionInstrumentRow(
            id=vna, version=1, inventory_number="СИ.002", name="S2VNA", doc_designation="S50180", instrument_type="ВАЦ",
            kind="Средство измерений", status="Действует", serial_number=SERIAL, verification_number="ПВ-1", vna_app="S2VNA",
            verified_at=NOW - timedelta(days=1), verification_due=NOW + timedelta(days=300)))
        session.flush()
        for key, number, name, serial in (("acm", "СИ.104", "АКМ ACM2520", ACM_SERIAL), ("cable1", "СИ.100", "Кабель порта 1", ""),
                                          ("cable2", "СИ.101", "Кабель порта 2", "")):
            session.add(ProductionInstrumentRow(id=ids[key], version=1, inventory_number=number, name=name, instrument_type="Оснастка",
                                                kind="Принадлежность", status="Действует", parent_id=vna, serial_number=serial))
        session.flush()
        registry = RfRepository(session)
        registry.save(vna, RfDetails((port("N", False, 18), port("N", False, 18)), "vna", True, "Паспорт", 0.0001, 200001))
        registry.save(ids["acm"], RfDetails((port(male=False), port(male=False)), "auto_calibration", True, "Паспорт"))
        for key in ("cable1", "cable2"):
            registry.save(ids[key], RfDetails((port("N"), port()), "test_cable", True, "Паспорт"))
        session.add(ScanAgentRow(machine_id="pc-1", pc_name="ОТК-ВАЦ", version="2.17.0", first_seen=NOW, last_seen=NOW))
        session.flush()
        session.add_all([
            VnaBindingRow(serial=SERIAL, machine_id="pc-1"),
            DeviceRow(machine_id="pc-1", kind="s2vna", device_id=SERIAL, name=NAME, present=True, last_seen=NOW),
            VnaControlRow(machine_id="pc-1", serial=SERIAL, source="s2vna", version=2, methods=["acm"], ops=OPS, reported_at=NOW)])
        session.commit()
    env = dict(sessions=sessions, ids=ids, clock=SimpleNamespace(now=NOW))
    task_id, _operation, cards = _real_plan_setup(env, patch, [("СИ.054", 1), ("СИ.055", 1)])
    for number, card_id in cards.items():
        _thru_file(env, card_id, number, 10e6, NOW)
    with sessions() as session:
        between = session.scalar(select(ProductionInstrumentRow.id).where(ProductionInstrumentRow.inventory_number == "СИ.050"))
    return [{"target": {"kind": "instrument", "instrument_id": str(between)}},
            {"target": {"kind": "assembly", "task_id": str(task_id), "position": 1}, "step_mhz": 4.5}]


def _sweep_post(client, ids, route: APIRoute) -> str:
    """A POST that only asks: answered without a refusal — so everything an answer reads was read — by the reading unit of work
    alone, and every table keeps its rows."""
    with pytest.MonkeyPatch.context() as patch:
        bodies = _bench_to_plan_on(ids["sessions"], patch)
        before = _row_counts(ids["sessions"])
        for body in bodies:
            ProbedReadUnitOfWork.entered = 0
            _as(MASTER, {"superadmin"}, {})
            response = client.post(route.path, json=body)
            assert response.status_code == 200, (route.path, response.status_code, response.text[:300])
            assert response.json()["refusal"] is None, (route.path, response.json()["refusal"])
            assert ProbedReadUnitOfWork.entered >= 1, f"{route.path}: не открыл единицу работы только для чтения"
        assert _row_counts(ids["sessions"]) == before, f"{route.path}: после запроса строк стало другое число"
    return route.path


def _sweep_one(client, ids, route: APIRoute) -> str:
    if any((method, route.path) in READS_BY_POST for method in route.methods):
        return _sweep_post(client, ids, route)
    path = route.path.replace("{operation_key:path}", "{operation_key}").format(**ids)
    params = QUERY.get(route.path, {})
    missing = _required_query(route) - set(params)
    assert not missing, f"{route.path}: назовите обязательные параметры {sorted(missing)} в QUERY"
    ProbedReadUnitOfWork.entered = 0
    _as(MASTER, {"superadmin"}, {})
    response = client.get(path, params=params)
    if response.status_code == 403:  # the fitter's own screens: as the assigned fitter
        ProbedReadUnitOfWork.entered = 0
        _as(OPERATOR, {"operator"}, {"myops": "edit"})
        response = client.get(path, params=params)
    assert response.status_code < 500, (route.path, response.status_code, response.text[:300])
    assert response.status_code not in {401, 403}, (route.path, response.status_code, response.text[:300])
    assert ProbedReadUnitOfWork.entered >= 1, f"{route.path}: не открыл единицу работы только для чтения"
    return route.path


def test_every_switched_get_runs_read_only_on_seeded_sqlite(tmp_path):
    # A file database: its own connection per unit of work, as on the preview — query_only stays on the reader's.
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'read.db'}", connect_args={"check_same_thread": False})
    try:
        create_schema(engine)
        with seeded_app(engine) as (client, ids):
            sweep_switched_gets(client, ids)
    finally:
        engine.dispose()


# --- the stage cascade of the plan previews and the VNA bench GETs take no production lock ---------------------------


def test_stage_previews_and_bench_gets_take_no_production_lock(tmp_path):
    """stage-preview / kb-progress used to build the WRITING cascade unit of work (BEGIN IMMEDIATE + the production
    resources lock) over the read factory's session factory. VNA bench GETs: state, history, targets, passport."""
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'cascade.db'}", connect_args={"check_same_thread": False})
    statements: list[str] = []
    try:
        create_schema(engine)
        event.listen(engine, "before_cursor_execute", lambda _c, _cur, statement, *_rest: statements.append(statement))
        with seeded_app(engine, resources=RecordingResources) as (client, ids):
            RecordingResources.acquired = 0
            statements.clear()
            for path, params in (
                ("/api/production/plan/stage-preview", QUERY["/api/production/plan/stage-preview"]),
                ("/api/production/plan/kb-progress", QUERY["/api/production/plan/kb-progress"]),
                ("/api/production/vna-bench/state", {}), ("/api/production/vna-bench/history", {}),
                ("/api/production/vna-bench/targets", {}),
                (f"/api/production/vna-bench/sessions/{ids['session_id']}/items/none/passport", {}),
            ):
                _as(MASTER, {"superadmin"}, {})
                response = client.get(path, params=params)
                assert response.status_code < 500, (path, response.status_code, response.text[:300])
                assert response.status_code not in {401, 403}, (path, response.status_code)
            assert RecordingResources.acquired == 0
            assert not [item for item in statements if "IMMEDIATE" in item.upper() or "pg_advisory" in item]
            # The writer, by contrast, still takes the lock: this is what the previews used to do.
            from app.workflows import stage_cascade
            writer = SqlAlchemyProductionUnitOfWork(sessionmaker(bind=engine), RecordingResources)
            with stage_cascade.cascade_uow_factory(lambda: writer)():
                pass
            assert RecordingResources.acquired == 1
            read = ProbedReadUnitOfWork(sessionmaker(bind=engine), RecordingResources)
            cascade = stage_cascade.cascade_uow_factory(lambda: read)
            assert cascade is not None
            with cascade() as uow:
                assert isinstance(uow, stage_cascade.SqlAlchemyStageCascadeReadUnitOfWork)
                with pytest.raises(ReadOnlyProductionUnitOfWork):
                    uow.commit()
            assert RecordingResources.acquired == 1
    finally:
        engine.dispose()


@pytest.mark.parametrize("pool", ["static", "file"])
def test_a_read_session_never_leaves_a_writer_read_only(tmp_path, pool):
    """CI f3f998c: a writer on the same SQLite engine saw PRAGMA query_only = 1 left by a read session. StaticPool (the
    in-memory tests) shares ONE connection between the read session and any writer open meanwhile; the file database
    of preview/demo runs on the app's own engine (`build_engine`, QueuePool). After a read, during an open read on the
    same thread and from another thread, the writer writes — and the read stays read-only."""
    import threading

    from app.database import build_engine

    engine = (create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                            poolclass=StaticPool) if pool == "static" else build_engine(f"sqlite:///{tmp_path / 'p.db'}"))
    try:
        create_schema(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

        def write(n):
            with SqlAlchemyProductionUnitOfWork(sessions) as uow:
                assert uow.session.execute(text("PRAGMA query_only")).scalar() == 0
                uow.session.add(IdentityUserRow(id=UUID(int=100 + n), login=f"w{n}", email=f"w{n}@example.test",
                                                name="W", department="", role="staff", site="ЦАР", active=True))
                uow.commit()

        def refuses(reader):
            with pytest.raises(OperationalError, match="readonly"):
                reader.session.execute(text("INSERT INTO production_sequences (name, value) VALUES ('t', 1)"))

        with SqlAlchemyProductionReadUnitOfWork(sessions) as reader:
            reader.operators.list()
        write(1)                                       # after a read
        with SqlAlchemyProductionReadUnitOfWork(sessions) as reader:
            reader.operators.list()
            write(2)                                   # while a read is open on the same thread
            refuses(reader)                            # ... which is still read-only
            errors = []
            thread = threading.Thread(target=lambda: _capture(errors, write, 3))
            thread.start()
            thread.join()
            assert errors == []                        # ... and from another thread
            refuses(reader)
        write(4)
        with SqlAlchemyProductionReadUnitOfWork(sessions) as reader:
            assert len(reader.session.scalars(select(IdentityUserRow)).all()) == 4
    finally:
        engine.dispose()


def _capture(errors, action, *args):
    try:
        action(*args)
    except Exception as error:  # noqa: BLE001 — reported by the test
        errors.append(error)
