"""0273: the audit journal and the evidence behind passports are neither changed nor deleted, whoever asks the database.

First the migrated database: seeded at the previous head, then migrated; every attempt is rolled back, so the tests of one
engine share it. Then the commands that delete a parent of such rows, on a schema built from the models — `tests/conftest.py`
puts the same guards there. SQLite always, PostgreSQL in loopback erp_stock_test (CI job migrations-pg)."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from itertools import count
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.main  # noqa: F401 — every table of the models
from app.modules.identity.infrastructure import (
    IdentityDocumentAckRow, IdentityDocumentRow, IdentityDocumentVersionRow, IdentityLeaveRequestRow,
    IdentityLeaveSignatureRow, IdentityUserRow, SqlAlchemyIdentityUnitOfWork,
)
from app.modules.identity.staff import StaffConflict, remove_employee
from app.modules.production.application import (
    AssignProductionCommand, LaunchProductionCommand, assign_production, launch_production,
)
from app.modules.production.baseline_infrastructure import ProductionPlanBaselineLineRow, ProductionPlanBaselineRow
from app.modules.production.cutting_application import restructure_reason
from app.modules.production.domain import ProductionOperation, ProductionValidationError
from app.modules.production.execution import StartWorkCommand, SubmitWorkCommand, start_work, submit_work
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionInstrumentRow, ProductionPlanEventRow, ProductionQcInspectionRow, ProductionQcReviewRow,
    ProductionSerialRow, ProductionTaskRow, ProductionVswrMeasurementRow, ProductionWorkSessionRow, ProductionWorkTimeLogRow,
    SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.plan import PlanEvent
from app.modules.production.vna_session_infrastructure import VnaArtifactRow, VnaBenchItemRow, VnaCommandRow, VnaSessionRow
from app.modules.production.vswr import VswrMeasurement, VswrVerdict
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.shared.clock import SHOP_TZ
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow, Base, purge_allowed
from app.workflows import autoplan_rollback, purge_project_tails as purge_command, test_rollback
from app.workflows.project_kitset import purge_project_tails
from app.workflows.rename_project import rename_project
from tests.evidence_guards import GUARDS, evidence_migration, evidence_unlocked
from tests.migrations.seed_any_revision import seed

BACKEND = Path(__file__).parents[2]
MIGRATION = evidence_migration()
AFTER, BEFORE = MIGRATION.revision, MIGRATION.down_revision
ENGINES = ("sqlite", "postgresql")

# What the database answers to an UPDATE and to a DELETE or a TRUNCATE, table by table.
REFUSALS = {
    "audit_events": ("Журнал действий только дополняется", "Журнал действий только дополняется"),
    "production_vswr_measurements": ("Замер КСВН не меняется", "Замер КСВН не меняется и не удаляется"),
    "production_vswr_files": ("Файл замера КСВН не меняется", "Файл замера КСВН не меняется и не удаляется"),
    "production_vswr_traces": ("Кривая замера КСВН не меняется", "Кривая замера КСВН не меняется и не удаляется"),
    "production_qc_inspections": ("Приёмка коробки ОТК не меняется", "Приёмка коробки ОТК не меняется и не удаляется"),
    "production_qc_decisions": ("Решение по браку ОТК остаётся у своей приёмки", "Решение по браку ОТК не удаляется"),
    "production_vna_artifacts": ("Файл сеанса ВАЦ не меняется", "Файл сеанса ВАЦ не меняется и не удаляется"),
    "identity_document_acks": ("Подпись «Ознакомлен» не меняется", "Подпись «Ознакомлен» не меняется и не удаляется"),
    "identity_leave_signatures": ("Подпись на заявлении не меняется", "Подпись на заявлении не меняется и не удаляется"),
    "warehouse_scan_agent_installs": ("Использованная установка агента не становится неиспользованной",
                                      "Использованная установка агента не удаляется"),
    # Here the UPDATE has been refused since 0101, 0105, 0118, 0226 and 0236.
    "production_plan_events": ("Журнал проекта только дополняется", "Журнал проекта удаляет только команда ERP"),
    "production_work_time_log": ("Журнал рабочего времени только дополняется",
                                 "Журнал рабочего времени удаляет только команда ERP"),
    "production_plan_baseline_lines": ("Базовый план не меняется", "Строки базового плана уходят только вместе с заданием"),
    "production_plan_baselines": ("Базовый план не меняется", "Базовый план не удаляется"),
    "production_passport_documents": ("Выданный паспорт качества не меняется", "Выданный паспорт качества не удаляется"),
    "production_batch_passport_documents": ("Выданный паспорт на партию не меняется", "Выданный паспорт на партию не удаляется"),
}
PURGED = ("production_plan_events", "production_work_time_log", "production_plan_baseline_lines")
REFUSED_BEFORE = {*PURGED, "production_plan_baselines", "production_passport_documents", "production_batch_passport_documents"}
KEY = {"production_vswr_files": "measurement_id", "production_vswr_traces": "measurement_id",
       "production_plan_baseline_lines": "task_id"}
OTHER = "00000000-0000-0000-0000-0000000000ff"
# Everywhere else an UPDATE is refused even when it changes nothing.
CHANGES = {
    "production_qc_decisions": (f"id = '{OTHER}'", f"inspection_id = '{OTHER}'"),
    "warehouse_scan_agent_installs": ("used_at = NULL, used_by_machine = NULL", "used_by_machine = 'другой ПК'"),
}


def _postgres_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (0273 not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    return url.set(drivername="postgresql+psycopg")


@contextmanager
def _postgres_schema():
    """The address of an empty schema of its own, dropped afterwards. Its sessions speak UTC, as on the CI runner: a moment
    written without a zone would otherwise be right on a PC in Berlin only."""
    url, name = _postgres_url(), f"erp_evidence_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(name))
    try:
        yield url.update_query_dict({"options": f"-csearch_path={name} -ctimezone=UTC"}).render_as_string(hide_password=False)
    finally:
        with admin.begin() as connection:
            connection.execute(DropSchema(name, cascade=True))
        admin.dispose()


def _config(url: str) -> Config:
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def _rows(engine, table: str) -> list[tuple]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(text(f"SELECT * FROM {table} ORDER BY 1, 2"))]


def _guards(bind) -> dict[tuple[str, str], str]:
    """Every enabled trigger and trigger function of the schema with its definition; `bind` — an engine or an open connection."""
    query = ("SELECT 'trigger', name, sql FROM sqlite_master WHERE type = 'trigger'" if bind.dialect.name == "sqlite" else
             "SELECT 'trigger', tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
             "WHERE NOT t.tgisinternal AND t.tgenabled <> 'D' AND c.relnamespace = current_schema()::regnamespace UNION ALL "
             "SELECT 'function', proname, prosrc FROM pg_proc WHERE pronamespace = current_schema()::regnamespace")
    with nullcontext(bind) if isinstance(bind, Connection) else bind.connect() as connection:
        return {(kind, name): definition for kind, name, definition in connection.execute(text(query))}


@pytest.fixture(scope="module", autouse=True)
def _own_database_only():
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("ERP_DATABASE_URL", raising=False)
        yield


@pytest.fixture(scope="module")
def sqlite_before(tmp_path_factory) -> Path:
    """An empty SQLite database at the revision before 0273 (the whole chain takes a while: copied, not repeated)."""
    path = tmp_path_factory.mktemp("before") / "erp.db"
    command.upgrade(_config(f"sqlite+pysqlite:///{path.as_posix()}"), BEFORE)
    return path


@pytest.fixture(scope="module", params=ENGINES)
def base(request, tmp_path_factory):
    """A database with rows in every table, seeded before 0273 and then migrated."""
    if request.param == "sqlite":
        address = nullcontext(_copy(request.getfixturevalue("sqlite_before"), tmp_path_factory.mktemp("evidence")))
    else:
        address = _postgres_schema()
    with address as url:
        engine = create_engine(url)   # a pool: the next transaction gets the same connection
        try:
            command.upgrade(_config(url), BEFORE)
            seed(engine)
            found = SimpleNamespace(engine=engine, config=_config(url), guards=_guards(engine),
                                    rows={table: _rows(engine, table) for table in REFUSALS})
            command.upgrade(found.config, AFTER)
            yield found
        finally:
            engine.dispose()


def _copy(database: Path, folder: Path) -> str:
    return f"sqlite+pysqlite:///{Path(shutil.copy(database, folder / 'copy.db')).as_posix()}"


def _refused(engine, message: str, statement: str) -> None:
    with engine.connect() as connection:   # closed without a commit
        with pytest.raises(DBAPIError, match=message):
            connection.execute(text(statement))


def _one(table: str) -> str:
    key = KEY.get(table, "id")
    return f"{key} = (SELECT {key} FROM {table} LIMIT 1)"


@pytest.mark.parametrize("table", sorted(REFUSALS))
def test_an_evidence_row_is_neither_changed_nor_deleted(base, table):
    changed, deleted = REFUSALS[table]
    key = KEY.get(table, "id")
    assert base.rows[table], "the seeder left the table empty — nothing is proven"
    for change in CHANGES.get(table, (f"{key} = {key}",)):
        _refused(base.engine, changed, f"UPDATE {table} SET {change}")
    _refused(base.engine, deleted, f"DELETE FROM {table} WHERE {_one(table)}")
    assert _rows(base.engine, table) == base.rows[table]   # neither the migration nor an attempt touched a row


@pytest.mark.parametrize("table", sorted(REFUSALS))
def test_an_evidence_table_is_not_emptied_at_once(base, table):
    """No row trigger sees a TRUNCATE: it has its own. SQLite has no such command; there it is a DELETE without WHERE."""
    _refused(base.engine, REFUSALS[table][1],
             f"TRUNCATE {table} CASCADE" if base.engine.dialect.name == "postgresql" else f"DELETE FROM {table}")
    assert _rows(base.engine, table) == base.rows[table]


def test_a_truncated_parent_does_not_take_the_evidence_along(base):
    """TRUNCATE … CASCADE follows every key, not only the cascading ones — and a named purge does not open it."""
    if base.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has no TRUNCATE")
    for parent in ("production_tasks", "identity_users", "identity_leave_requests"):
        with Session(base.engine) as session, pytest.raises(DBAPIError, match=r"\(0273\)"):
            with purge_allowed(session, "проверка"):
                session.execute(text(f"TRUNCATE {parent} CASCADE"))


def test_a_box_decision_is_amended_with_its_inspection_kept(base):
    """«Исправить решение» and «Списать остаток доработки» overwrite the decision; the journal keeps the previous one."""
    with base.engine.connect() as connection:
        amended = connection.execute(text(
            "UPDATE production_qc_decisions SET disposition = 'Списание', decided_by = 'Мастер', act_reference = 'Акт 2', "
            "decided_at = '2026-12-23 10:00:00'"))
        assert amended.rowcount == len(base.rows["production_qc_decisions"])


def test_only_a_used_agent_install_is_kept(base):
    """Issued and never used — may go; used — its id still follows the key of the PC (`scan_jobs.enroll_agent`)."""
    issued = ("INSERT INTO warehouse_scan_agent_installs (id, token_hash, created_by, created_by_name, created_at, expires_at) "
              f"VALUES ('{OTHER}', 'hash', '{OTHER}', 'Администратор', '2026-12-23 10:00:00', '2026-12-23 10:15:00')")
    table = "warehouse_scan_agent_installs"
    with base.engine.connect() as connection:
        connection.execute(text(issued))
        assert connection.execute(text(f"DELETE FROM {table} WHERE id = '{OTHER}'")).rowcount == 1
        connection.execute(text(issued))
        redeemed = f"UPDATE {table} SET used_at = '2026-12-23 10:05:00', used_by_machine = 'ПК' WHERE id = '{OTHER}'"
        assert connection.execute(text(redeemed)).rowcount == 1
        renamed = f"UPDATE {table} SET id = '{OTHER.replace('ff', 'fe')}' WHERE id = '{OTHER}'"
        assert connection.execute(text(renamed)).rowcount == 1


def test_a_deleted_leave_request_does_not_take_its_signatures_along(base):
    """The key cascades (0095); no command deletes a request, and the database refuses whoever tries."""
    with base.engine.connect() as connection:
        if base.engine.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        with pytest.raises(DBAPIError, match="Подпись на заявлении не меняется и не удаляется"):
            connection.execute(text("DELETE FROM identity_leave_requests WHERE id IN "
                                    "(SELECT request_id FROM identity_leave_signatures)"))
        connection.rollback()
        if base.engine.dialect.name == "sqlite":
            connection.exec_driver_sql("PRAGMA foreign_keys = OFF")


# --- the named exception ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("table", PURGED)
def test_a_named_purge_deletes_history_inside_its_block_only(base, table):
    refusal = REFUSALS[table][1]
    ways = [(f"DELETE FROM {table} WHERE {_one(table)}", f"DELETE FROM {table}", len(base.rows[table]) - 1)]
    if base.engine.dialect.name == "postgresql":
        ways.append((f"TRUNCATE {table}", f"TRUNCATE {table}", 0))
    for purge, again, left in ways:
        with Session(base.engine) as session:
            with purge_allowed(session, "проверка"):
                session.execute(text(purge))
                assert session.scalar(text(f"SELECT count(*) FROM {table}")) == left
            with pytest.raises(DBAPIError, match=refusal):   # the same transaction, after the block
                session.execute(text(again))
            session.rollback()
            with pytest.raises(DBAPIError, match=refusal):   # the next transaction of the same connection
                session.execute(text(again))
    assert _rows(base.engine, table) == base.rows[table]


def test_the_exception_opens_neither_an_update_nor_another_table(base):
    others = sorted(REFUSALS.keys() - set(PURGED))
    refused = [(REFUSALS[table][1], f"DELETE FROM {table}") for table in others]
    refused += [(REFUSALS[table][0], f"UPDATE {table} SET {KEY.get(table, 'id')} = {KEY.get(table, 'id')}") for table in PURGED]
    if base.engine.dialect.name == "postgresql":
        refused += [(REFUSALS[table][1], f"TRUNCATE {table} CASCADE") for table in others]
    for message, statement in refused:
        with Session(base.engine) as session, pytest.raises(DBAPIError, match=message):
            with purge_allowed(session, "проверка"):
                session.execute(text(statement))


def test_a_failed_purge_leaves_no_exception_behind(base):
    with Session(base.engine) as session:
        with pytest.raises(DBAPIError, match="Журнал действий"), purge_allowed(session, "проверка"):
            session.execute(text("DELETE FROM audit_events"))
        session.rollback()
        with pytest.raises(DBAPIError, match="Журнал проекта удаляет только команда ERP"):
            session.execute(text("DELETE FROM production_plan_events"))


def test_an_error_of_the_code_inside_the_block_closes_the_exception_too(base):
    """The database has seen no error: the transaction goes on, and must go on without the exception."""
    with Session(base.engine) as session:
        with pytest.raises(LookupError), purge_allowed(session, "проверка"):
            raise LookupError
        with pytest.raises(DBAPIError, match="Журнал проекта удаляет только команда ERP"):
            session.execute(text("DELETE FROM production_plan_events"))


def test_a_purge_has_to_be_named(base):
    with Session(base.engine) as session, pytest.raises(ValueError):
        with purge_allowed(session, "  "):
            pytest.fail("the block must not run")


def test_the_setting_dies_with_its_transaction_and_counts_only_with_a_name(base):
    """PostgreSQL's own words for the exception: `SET LOCAL erp.allow_purge = '<reason>'`."""
    if base.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has no session settings: its exception is the block of `purge_allowed`")
    purge, refusal = f"DELETE FROM {PURGED[0]} WHERE {_one(PURGED[0])}", REFUSALS[PURGED[0]][1]
    with base.engine.connect() as connection:
        for end in ("commit", "rollback"):
            transaction = connection.begin()
            connection.execute(text("SET LOCAL erp.allow_purge = 'проверка'"))
            attempt = connection.begin_nested()
            assert connection.execute(text(purge)).rowcount == 1
            attempt.rollback()   # the row comes back, the setting stays until the transaction ends
            getattr(transaction, end)()
            with pytest.raises(DBAPIError, match=refusal):
                connection.execute(text(purge))
            connection.rollback()
        connection.execute(text("SET LOCAL erp.allow_purge = '  '"))
        with pytest.raises(DBAPIError, match=refusal):
            connection.execute(text(purge))


def test_a_connection_outside_the_erp_cannot_purge_on_sqlite(base):
    """The exception is a function of the ERP's own connections: a bare one deletes nothing."""
    if base.engine.dialect.name != "sqlite":
        pytest.skip("SQLite only")
    bare = sqlite3.connect(base.engine.url.database)
    try:
        with pytest.raises(sqlite3.OperationalError, match="erp_allow_purge"):
            bare.execute("DELETE FROM production_plan_events")
        with pytest.raises(sqlite3.IntegrityError, match="Журнал действий"):
            bare.execute("DELETE FROM audit_events")
    finally:
        bare.close()


def test_only_the_named_purgers_use_the_exception():
    """A new purge is a decision, not a side effect: it is added here with its reason. Nothing switches the triggers off."""
    users, setters, switches = {}, set(), set()
    for folder in (BACKEND / "app", BACKEND.parent / "scripts", BACKEND.parent / "deploy"):
        for path in folder.rglob("*"):
            if path.suffix not in {".py", ".sh", ".sql", ".ps1", ".mjs"}:
                continue
            source = path.read_text(encoding="utf-8", errors="replace")
            name = path.relative_to(folder).as_posix()
            if calls := source.count("purge_allowed("):
                users[name] = calls
            if "allow_purge" in source:
                setters.add(name)
            if re.search(r"session_replication_role|\b(?:disable|drop)\s+trigger\b", source, re.IGNORECASE):
                switches.add(name)
    assert (setters, switches) == ({"shared/persistence.py"}, set())
    assert users == {
        "shared/persistence.py": 1,                  # its definition
        "modules/production/infrastructure.py": 2,   # the journal of a deleted project; a deleted task's baseline lines
        "workflows/autoplan_rollback.py": 2,         # the same lines; the journal rows of the window
        "workflows/rename_project.py": 1,            # rows replaced under the same keys
        "workflows/test_rollback.py": 2,             # the time log and the journal rows of the test
    }


# --- the migration itself ---------------------------------------------------------------------------------------------


def test_the_downgrade_takes_away_exactly_what_the_upgrade_added(base):
    after = _guards(base.engine)
    expected = {("trigger", f"{table}_no_delete") for table in REFUSALS}
    expected |= {("trigger", f"{table}_no_update") for table in REFUSALS.keys() - REFUSED_BEFORE}
    if base.engine.dialect.name == "postgresql":
        expected |= {("trigger", f"{table}_no_truncate") for table in REFUSALS} | {("function", "evidence_row_refuse")}
    assert after.keys() - base.guards.keys() == expected
    assert {key: after[key] for key in base.guards} == base.guards   # the older refusals stay as they were

    command.downgrade(base.config, BEFORE)
    assert _guards(base.engine) == base.guards
    command.upgrade(base.config, AFTER)
    assert _guards(base.engine) == after
    assert {table: _rows(base.engine, table) for table in REFUSALS} == base.rows


# A new database takes its triggers from this text, the shop's one took them when 0273 ran there: after the merge the text stays.
TEXTS = {
    "sqlite": "552a34b7e7b5df4394cda95784fef0212aa32de0e08a9f511f56639c81484fd9",
    "postgresql": "d4feb390eb375f8adce28250e8ee2a23a1716d938d0d2a69fcd114dd0c046818",
}


@pytest.mark.parametrize("dialect", ENGINES)
def test_the_texts_of_0273_are_frozen(dialect):
    """Another rule is another migration with its own texts; `tests/evidence_guards.py` then names that one."""
    assert sha256("\n".join(MIGRATION.statements(dialect)).encode("utf-8")).hexdigest() == TEXTS[dialect]


@pytest.mark.parametrize("dialect", ENGINES)
def test_the_head_still_has_every_guard(dialect, request, tmp_path):
    """A later migration may drop or switch off a trigger, or rebuild one of these tables on SQLite (batch_alter_table) and
    lose its triggers silently."""
    address = _postgres_schema() if dialect == "postgresql" else nullcontext(_copy(request.getfixturevalue("sqlite_before"), tmp_path))
    with address as url:
        command.upgrade(_config(url), "head")
        engine = create_engine(url, poolclass=NullPool)
        guards = {name for _kind, name in _guards(engine)}
        engine.dispose()
    if dialect == "postgresql":
        assert {f"{table}_no_truncate" for table in REFUSALS} | {"evidence_row_refuse"} <= guards
    assert {f"{table}_no_delete" for table in REFUSALS} <= guards
    assert {f"{table}_no_update" for table in REFUSALS.keys() - REFUSED_BEFORE} <= guards
    assert {"production_plan_events_no_update", "production_work_time_log_no_update", "production_plan_baselines_no_update",
            "production_plan_baseline_lines_no_update", "trg_production_passport_immutable",
            "trg_production_batch_passport_immutable"} <= guards


def test_alembic_leaves_the_loggers_of_the_process_on(tmp_path):
    """`fileConfig` used to switch off every logger made before it: `caplog` of a later test in the same process saw nothing."""
    logger = logging.getLogger("erp.test.made_before_alembic")
    command.current(_config(f"sqlite+pysqlite:///{(tmp_path / 'empty.db').as_posix()}"))
    assert not logger.disabled


# --- who deletes a parent of such rows --------------------------------------------------------------------------------

NOW = datetime(2026, 12, 23, 9, 0, tzinfo=SHOP_TZ)   # as the application stamps it (`shop_now`)
ACTOR = Actor(id=uuid4(), name="Технолог", department="Производство")
EVIDENCE = "по изделиям есть замер, проверка ОТК или сеанс ВАЦ"   # why a task stays
_numbers = count(101)


def _project() -> str:
    return f"{next(_numbers)}К.4"


@pytest.fixture(scope="module", params=ENGINES)
def shop(request):
    """The models' schema; on PostgreSQL its keys wait for COMMIT, as `migrations/env.py` leaves them."""
    if request.param == "sqlite":
        engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        yield Shop(engine)
        engine.dispose()
        return
    with _postgres_schema() as url:
        engine = create_engine(url, poolclass=NullPool)
        yield Shop(engine)
        engine.dispose()


class Shop:
    def __init__(self, engine):
        self.engine, self.sessions = engine, sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        Base.metadata.create_all(engine)
        if engine.dialect.name == "postgresql":
            with engine.begin() as connection:
                keys = connection.execute(text(
                    "SELECT format('ALTER TABLE %I ALTER CONSTRAINT %I DEFERRABLE INITIALLY DEFERRED', t.relname, c.conname) "
                    "FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
                    "WHERE c.contype = 'f' AND c.connamespace = current_schema()::regnamespace")).scalars().all()
                for statement in keys:
                    connection.exec_driver_sql(statement)
        self.add(IdentityUserRow(id=ACTOR.id, login="technologist", email="technologist@example.test", name=ACTOR.name,
                                 department=ACTOR.department, role="admin", site="ЦАР", active=True))

    def production(self):
        return SqlAlchemyProductionUnitOfWork(self.sessions)

    def identity(self):
        return SqlAlchemyIdentityUnitOfWork(self.sessions)

    def add(self, *rows) -> None:
        with self.sessions() as session:
            session.add_all(rows)
            session.commit()

    def count(self, model, *where) -> int:
        with self.sessions() as session:
            return session.scalar(select(func.count()).select_from(model).where(*where))

    def person(self, name: str) -> Actor:
        row = IdentityUserRow(id=uuid4(), login=f"p{uuid4().hex}", email=f"{uuid4().hex}@example.test", name=name,
                              department="Цех", role="staff", site="ЦАР", active=True)
        self.add(row)
        return Actor(id=row.id, name=name, department="Цех")

    def task(self, project: str, item: str = "КБ1"):
        operation = ProductionOperation.create(position=1, code="OP-01", stage="Сборка", description="", quantity=1,
                                               seconds_per_unit=Decimal(60), setup_seconds=Decimal(0))
        task = launch_production(LaunchProductionCommand(
            idempotency_key=f"evidence:{uuid4()}", project=project, item=item, name="Жгут", quantity=1,
            fulfillment_request_id=None, deadline=None, operations=(operation,), actor=ACTOR, now=NOW), self.production())
        return task

    def serial(self, task):
        with self.sessions() as session:
            return session.scalars(select(ProductionSerialRow.id).where(ProductionSerialRow.task_id == task.id)).one()

    def instrument(self) -> UUID:
        card = uuid4()
        self.add(ProductionInstrumentRow(id=card, version=1, inventory_number=f"СИ.{card.hex[:8]}", name="ВАЦ",
                                         instrument_type="ВАЦ", kind="Принадлежность", category="ВО", status="Действует"))
        return card

    def measurement(self, task, by: Actor = ACTOR) -> VswrMeasurement:
        return VswrMeasurement(
            id=uuid4(), serial_id=self.serial(task), attempt=1, instrument_id=self.instrument(), band_from_mhz=Decimal(10),
            band_to_mhz=Decimal(3000), max_vswr=Decimal("1.1"), max_vswr_mhz=Decimal(1000), norm={},
            norm_vswr_max=Decimal("1.35"), verdict=VswrVerdict.PASS, verdict_manual=False, verdict_reason="",
            inspector_id=by.id, inspector_name=by.name, measured_at=NOW, file_name="x.csv", points=2)

    # Each of the four leaves evidence of an item on whose task nobody pressed «Начать».

    def measured(self, task, by: Actor = ACTOR) -> None:
        measurement = self.measurement(task, by)
        with self.production() as uow:
            uow.vswr.add(measurement, b"x")
            uow.commit()

    def reviewed(self, task) -> None:
        self.add(ProductionQcReviewRow(id=uuid4(), serial_id=self.serial(task), attempt=1, state="open", version=1, opened_at=NOW))

    def in_session(self, task) -> None:
        """An ОТК session of the VNA for this task, closed with nothing recorded."""
        self.add(self._session("assembly", task_id=task.id, operation_id=task.operations[0].id, product_position=1))

    def connected(self, task) -> None:
        """A borderline first connection on the bench: its series was never finished, so there is no КСВН record."""
        session, sweep, file = self._session("bench"), uuid4(), uuid4()
        self.add(session)
        self.add(VnaCommandRow(id=sweep, session_id=session.id, expected_version=1, expected_step=0, op="device_status", args={},
                               status="done", result={}, created_at=NOW))
        self.add(VnaArtifactRow(id=file, session_id=session.id, command_id=sweep, file_name="a.s2p", content=b"x", sha256="a" * 64,
                                evidence={}, created_at=NOW))
        self.add(VnaBenchItemRow(id=uuid4(), session_id=session.id, command_id=sweep, artifact_id=file, run_id=uuid4(),
                                 group_id=uuid4(), connection_no=1, kind="assembly", target="dut", task_id=task.id,
                                 product_position=1, verdict="border", result={}, created_at=NOW))

    def _session(self, purpose: str, **of_the_task) -> VnaSessionRow:
        return VnaSessionRow(id=uuid4(), state="aborted", version=1, step=0, operator_id=ACTOR.id, machine_id="ПК ОТК",
                             instrument_id=self.instrument(), instrument_serial="123", purpose=purpose, snapshot={}, steps=[],
                             created_at=NOW, updated_at=NOW, **of_the_task)

    def in_baseline(self, task) -> None:
        """The task is a line of a plan snapshot; the snapshot itself outlives it."""
        header = uuid4()
        with self.sessions() as session:
            number = (session.scalar(select(func.max(ProductionPlanBaselineRow.number))) or 0) + 1
            session.add(ProductionPlanBaselineRow(id=header, number=number, created_at=NOW, created_by_id=ACTOR.id,
                                                  created_by=ACTOR.name, skipped=0))
            session.flush()
            session.add(ProductionPlanBaselineLineRow(
                baseline_id=header, task_id=task.id, task_number=task.number, project=task.project, item=task.item,
                planned_start=NOW, planned_finish=NOW + timedelta(hours=1), quantity=1))
            session.commit()

    def note(self, project: str):
        with self.production() as uow:
            stored = uow.plan_events.add(PlanEvent(project=project, occurred_at=NOW, who=ACTOR.name, kind="Комментарий", text="ждём"))
            uow.commit()
            return stored.id

    def stage_moved(self, project: str, at: datetime):
        """The stage of КБ1 changed by hand on «Проекты»: a journal row and its audit event."""
        with self.production() as uow:
            stored = uow.plan_events.add(PlanEvent(project=project, occurred_at=at, who=ACTOR.name, kind="Этап КБ", item_index="КБ1",
                                                   text="В работе → ОТК", value="ОТК", from_value="В работе"))
            uow.commit()
        self.add(AuditEventRow(id=uuid4(), aggregate_id=stored.id, event_type="production.stage_changed", actor_id=ACTOR.id,
                               actor_name=ACTOR.name, actor_department="", occurred_at=at,
                               details={"project": project, "value": "ОТК", "changes": ["КБ1: В работе → ОТК"]}))
        return stored.id

    def worked(self, task, by: Actor = ACTOR):
        """A finished work session with its line in the time log."""
        session_id, operation = uuid4(), task.operations[0]
        with self.sessions() as session:
            session.add(ProductionWorkSessionRow(id=session_id, task_id=task.id, operation_id=operation.id, operator_id=by.id,
                                                 started_at=NOW, status="Завершена", pause_seconds=0))
            session.flush()
            session.add(ProductionWorkTimeLogRow(
                id=uuid4(), idempotency_key=uuid4().hex, session_id=session_id, sequence=0, event="start", occurred_at=NOW,
                task_id=task.id, operation_id=operation.id, operator_id=by.id, operator_name=by.name, actor_id=by.id,
                actor_name=by.name, project=task.project, item=task.item, task_number=task.number, operation_code=operation.code,
                stage=operation.stage, position=1, seconds_per_unit=Decimal(60), setup_seconds=Decimal(0),
                planned_norm_seconds=60))
            session.commit()
        return session_id


def test_a_schema_built_from_the_models_has_the_same_guards(shop):
    """`tests/evidence_guards.py`: otherwise most suites would pass without the guards production has."""
    dialect = shop.engine.dialect.name
    triggers = {name for kind, name in _guards(shop.engine) if kind == "trigger"}
    assert triggers == {statement.split()[2] for name in GUARDS for statement in evidence_migration(name).statements(dialect)
                        if statement.startswith("CREATE TRIGGER")}
    if dialect == "postgresql":   # an empty table is no exception
        assert _rows(shop.engine, "production_vna_artifacts") == []
        _refused(shop.engine, REFUSALS["production_vna_artifacts"][1], "TRUNCATE production_vna_artifacts CASCADE")


def test_an_old_row_is_made_with_the_guards_off_one_table(shop):
    """`evidence_unlocked`, the way of the suites: rewritten inside the block, refused again after it."""
    row = AuditEventRow(id=uuid4(), aggregate_id=ACTOR.id, event_type="проверка", actor_id=ACTOR.id, actor_name=ACTOR.name,
                        actor_department="", occurred_at=NOW, details={})
    shop.add(row)
    whole = _guards(shop.engine)
    with shop.sessions() as session:
        with evidence_unlocked(session, "audit_events"):
            off = whole.keys() - _guards(session.connection()).keys()
            session.get(AuditEventRow, row.id).details = {"прежняя": "форма"}
        session.commit()
    events = ("update", "delete", "truncate") if shop.engine.dialect.name == "postgresql" else ("update", "delete")
    assert off == {("trigger", f"audit_events_no_{event}") for event in events}
    assert _guards(shop.engine) == whole
    with shop.sessions() as session:
        assert session.get(AuditEventRow, row.id).details == {"прежняя": "форма"}
    _refused(shop.engine, REFUSALS["audit_events"][1], "DELETE FROM audit_events")


def _refused_by_hand(shop, project: str, *tables: str) -> None:
    """The very rows a command is about to delete: without it the database gives none of them away."""
    with shop.engine.connect() as connection:
        for table in tables:
            assert connection.scalar(text(f"SELECT count(*) FROM {table} WHERE project = '{project}'")), f"no row in {table}"
    for table in tables:
        _refused(shop.engine, REFUSALS[table][1], f"DELETE FROM {table} WHERE project = '{project}'")


def _lines_of(shop, task) -> int:
    return shop.count(ProductionPlanBaselineLineRow, ProductionPlanBaselineLineRow.task_id == task.id)


EVIDENCE_OF_AN_ITEM = ("measured", "reviewed", "in_session", "connected")


def test_a_purged_project_leaves_measured_and_inspected_tasks_and_says_why(shop):
    """«Удалить проект» and the CLI `purge_project_tails`. PostgreSQL used to stop the whole purge at the key of the
    measured item with its own words; SQLite deleted the item from under its measurement."""
    project = _project()
    free, *held = (shop.task(project, f"КБ{number}") for number in range(1, len(EVIDENCE_OF_AN_ITEM) + 2))
    for task in (free, *held):
        shop.in_baseline(task)
    for task, evidence in zip(held, EVIDENCE_OF_AN_ITEM):
        getattr(shop, evidence)(task)
    shop.note(project)
    journal = shop.count(AuditEventRow)

    tails = purge_project_tails(project, ACTOR, NOW, production_uow=shop.production)

    assert [(entry.label, entry.reason) for entry in tails.kept] == [(f"{task.number} · {task.item}", EVIDENCE) for task in held]
    assert [shop.count(ProductionTaskRow, ProductionTaskRow.id == task.id) for task in (free, *held)] == [0, 1, 1, 1, 1]
    assert shop.count(ProductionVswrMeasurementRow, ProductionVswrMeasurementRow.serial_id == shop.serial(held[0])) == 1
    assert shop.count(ProductionPlanEventRow, ProductionPlanEventRow.project == project) == 0
    if shop.engine.dialect.name == "postgresql":   # by the cascade of the key; SQLite does not enforce keys here
        assert [_lines_of(shop, task) for task in (free, *held)] == [0, 1, 1, 1, 1]
    assert shop.count(AuditEventRow) == journal + 2   # the journal rows and the task are named, nothing was taken away


def test_the_purge_command_takes_the_history_of_a_deleted_project(shop):
    """`python -m app.workflows.purge_project_tails <№> --yes`, past its arguments: the card is gone, the tails are not."""
    project = _project()
    task = shop.task(project)
    shop.in_baseline(task)
    shop.note(project)
    _refused_by_hand(shop, project, "production_plan_events", "production_plan_baseline_lines")

    state = SimpleNamespace(production_uow_factory=shop.production, techcards_uow_factory=lambda: SqlAlchemyTechcardsUnitOfWork(shop.sessions))
    report, code = purge_command.run([project], state, ACTOR, NOW, apply=True)

    assert code == 0 and f"удалено: {task.number} · КБ1" in report
    assert shop.count(ProductionPlanEventRow, ProductionPlanEventRow.project == project) == 0
    assert shop.count(ProductionTaskRow, ProductionTaskRow.id == task.id) == 0
    if shop.engine.dialect.name == "postgresql":   # by the cascade of the key; SQLite does not enforce keys here
        assert _lines_of(shop, task) == 0


def test_a_measurement_being_recorded_is_waited_for_and_keeps_its_task(shop):
    """It holds the row of the task, the purge — the project: unseen, the two met at the keys, in a deadlock."""
    if shop.engine.dialect.name != "postgresql":
        pytest.skip("SQLite writes one at a time")
    project, outcome = _project(), []
    task = shop.task(project)
    measurement = shop.measurement(task)

    def purge() -> None:
        try:
            outcome.append(purge_project_tails(project, ACTOR, NOW, production_uow=shop.production))
        except Exception as error:  # noqa: BLE001 — shown by the assertion below
            outcome.append(error)

    purging = threading.Thread(target=purge)
    with shop.production() as uow:
        uow.vswr.lock_task(task.id)
        purging.start()
        purging.join(1)
        assert purging.is_alive(), outcome
        uow.vswr.add(measurement, b"x")
        uow.commit()
    purging.join(20)
    assert [[entry.reason for entry in tails.kept] for tails in outcome] == [[EVIDENCE]], outcome
    assert shop.count(ProductionVswrMeasurementRow, ProductionVswrMeasurementRow.id == measurement.id) == 1


@pytest.mark.parametrize("evidence", EVIDENCE_OF_AN_ITEM)
def test_a_task_with_evidence_is_refused_before_the_database_is_asked(shop, evidence):
    task = shop.task(_project())
    getattr(shop, evidence)(task)
    with shop.production() as uow, pytest.raises(ProductionValidationError, match="есть замер, проверка ОТК или сеанс ВАЦ — используйте отмену"):
        uow.production.delete(task.id)
    assert shop.count(ProductionTaskRow, ProductionTaskRow.id == task.id) == 1


def test_an_operation_with_a_time_log_is_not_dropped_from_its_route(shop):
    """«Обновить состав ПФ» replaces the operations of a task; the log of a dropped one would go with it."""
    task = shop.task(_project())
    with shop.production() as uow:
        assert restructure_reason(uow.production.get(task.id), uow) == ""
    shop.worked(task)
    with shop.production() as uow:
        assert restructure_reason(uow.production.get(task.id), uow).startswith("По заданию уже есть работа")


def test_an_autoplan_rollback_leaves_a_measured_task_and_takes_the_rest(shop):
    project = _project()
    free, measured = shop.task(project, "КБ1"), shop.task(project, "КБ2")
    for task in (free, measured):
        shop.in_baseline(task)
    shop.measured(measured)
    note = shop.note(project)
    applied = NOW + timedelta(minutes=5)
    shop.add(AuditEventRow(id=uuid4(), aggregate_id=ACTOR.id, event_type=autoplan_rollback.APPLIED, actor_id=ACTOR.id,
                           actor_name=ACTOR.name, actor_department="", occurred_at=applied,
                           details={"created": [free.number, measured.number], "tasks": []}),
             AuditEventRow(id=uuid4(), aggregate_id=note, event_type=autoplan_rollback.PLAN_EVENT_ADDED, actor_id=ACTOR.id,
                           actor_name=ACTOR.name, actor_department="", occurred_at=applied, details={}))
    _refused_by_hand(shop, project, "production_plan_events", "production_plan_baseline_lines")

    report, code = autoplan_rollback.run(shop.sessions, since=NOW, until=NOW + timedelta(hours=1), apply=True, now=NOW + timedelta(hours=2))

    assert code == 0
    assert f"{measured.number} ({project} · КБ2): не удаляется — по его изделиям есть замер, проверка ОТК или сеанс ВАЦ" in report
    assert [shop.count(ProductionTaskRow, ProductionTaskRow.id == task.id) for task in (free, measured)] == [0, 1]
    assert [_lines_of(shop, task) for task in (free, measured)] == [0, 1]
    assert shop.count(ProductionPlanEventRow, ProductionPlanEventRow.id == note) == 0


def test_a_test_rollback_takes_its_time_log_and_journal_rows(shop):
    """The tester worked for an employee and moved the stage of the КБ by hand; the employee's own work and a note stay."""
    project, employee, minute = _project(), shop.person("Монтажник"), timedelta(minutes=1)
    task = shop.task(project)
    real, note = shop.worked(task, employee), shop.note(project)
    task, _ = assign_production(AssignProductionCommand(
        task_id=task.id, expected_version=task.version, operation_id=task.operations[0].id, operator_ids=(employee.id,),
        requested_start=NOW, actor=ACTOR, now=NOW), shop.production())
    tried = start_work(StartWorkCommand(
        task_id=task.id, operation_id=task.operations[0].id, box_numbers=(), actor=ACTOR, now=NOW + 5 * minute, performer=employee,
    ), shop.production()).id
    submit_work(SubmitWorkCommand(
        session_id=tried, actor=ACTOR, now=NOW + 9 * minute, good_quantity=Decimal(1), defect_quantity=Decimal(0),
        defect_character="", defect_description="", performer=employee), shop.production())
    moved = shop.stage_moved(project, NOW + 10 * minute)
    log, events = ProductionWorkTimeLogRow, ProductionPlanEventRow
    assert shop.count(log, log.session_id == tried) == 2   # started, handed in
    _refused_by_hand(shop, project, "production_plan_events", "production_work_time_log")

    report, code = test_rollback.run(shop.sessions, since=NOW + minute, until=NOW + 60 * minute, actor=str(ACTOR.id), employee=None,
                                     apply=True, now=NOW + 90 * minute)

    assert code == 0, report
    assert [shop.count(log, log.session_id == item) for item in (tried, real)] == [0, 1], report
    assert [shop.count(events, events.id == item) for item in (moved, note)] == [0, 1], report


def test_a_renamed_project_keeps_its_history_rows_under_their_keys(shop):
    old, new = _project(), _project()
    task = shop.task(old, f"{old}КБ1")
    shop.in_baseline(task)
    session_id, note = shop.worked(task), shop.note(old)
    with SqlAlchemyTechcardsUnitOfWork(shop.sessions) as uow:
        uow.kitsets.save(Kitset(project=old, customer="Заказчик", calc_source="", updated_at=NOW, updated_by=ACTOR.name,
                                created_at=NOW, assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal(1)),)))
        uow.commit()

    rename_project(shop.engine, old, new, apply=True, now=NOW)

    with shop.sessions() as session:
        assert session.get(ProductionPlanEventRow, note).project == new
        log = session.scalars(select(ProductionWorkTimeLogRow).where(ProductionWorkTimeLogRow.session_id == session_id)).one()
        line = session.scalars(select(ProductionPlanBaselineLineRow).where(ProductionPlanBaselineLineRow.task_id == task.id)).one()
        assert [(row.project, row.item) for row in (log, line)] == [(new, f"{new}КБ1")] * 2


def _acknowledged(shop, person: Actor) -> None:
    document, version = uuid4(), uuid4()
    with shop.sessions() as session:
        session.add(IdentityDocumentRow(id=document, title="Инструкция", kind="other", scope="all", created_by=ACTOR.id, created_at=NOW))
        session.flush()
        session.add(IdentityDocumentVersionRow(id=version, document_id=document, version_no=1, file_name="a.pdf", size=1,
                                               sha256="a" * 64, content=b"x", uploaded_by=ACTOR.id, uploaded_at=NOW))
        session.flush()
        session.add(IdentityDocumentAckRow(id=uuid4(), version_id=version, user_id=person.id, signed_at=NOW, method="pin", sha256="a" * 64))
        session.commit()


def _signed_leave(shop, person: Actor) -> None:
    """The signature of a manager on somebody else's request."""
    request = uuid4()
    with shop.sessions() as session:
        session.add(IdentityLeaveRequestRow(
            id=request, employee_id=ACTOR.id, kind="day_off", from_date=date(2026, 12, 28), to_date=date(2026, 12, 28),
            status="approved", content_version=1, content_sha256="b" * 64, version=1, created_at=NOW, updated_at=NOW))
        session.flush()
        session.add(IdentityLeaveSignatureRow(
            id=uuid4(), request_id=request, step="manager", decision="approved", signer_id=person.id, signer_name=person.name,
            signed_at=NOW, method="pin", content_version=1, content_sha256="b" * 64))
        session.commit()


def _inspected(shop, person: Actor) -> None:
    task, box = shop.task(_project()), uuid4()
    with shop.sessions() as session:
        session.add(ProductionBoxRow(
            id=box, number=None, version=1, task_id=task.id, operation_id=task.operations[0].id, item=task.item,
            operation_position=1, operator_id=ACTOR.id, quantity=Decimal(1), consumed=Decimal(0), reserved=Decimal(0),
            status="Подтверждена", created_at=NOW, return_reason=""))
        session.flush()
        session.add(ProductionQcInspectionRow(id=uuid4(), box_id=box, inspector_id=person.id, inspected_at=NOW, accepted=1,
                                              rejected=0, defect_character="", defect_description=""))
        session.commit()


EVIDENCE_OF_A_PERSON = {
    "document-ack": (_acknowledged, IdentityDocumentAckRow.user_id),
    "leave-signature": (_signed_leave, IdentityLeaveSignatureRow.signer_id),
    "vswr-measurement": (lambda shop, person: shop.measured(shop.task(_project()), person),
                         ProductionVswrMeasurementRow.inspector_id),
    "box-inspection": (_inspected, ProductionQcInspectionRow.inspector_id),
    "work-time-log": (lambda shop, person: shop.worked(shop.task(_project()), person),
                      ProductionWorkTimeLogRow.operator_id),
}


@pytest.mark.parametrize("evidence", sorted(EVIDENCE_OF_A_PERSON))
def test_a_person_who_signed_evidence_is_switched_off_not_erased(shop, evidence):
    """«Удалить» on «Сотрудники»."""
    leave_it, column = EVIDENCE_OF_A_PERSON[evidence]
    person = shop.person("Контролёр")
    leave_it(shop, person)

    removed = remove_employee(person.id, ACTOR, NOW, shop.identity(), actor_level="superadmin")

    assert removed.deleted is False
    with shop.sessions() as session:
        assert session.get(IdentityUserRow, person.id).active is False
        assert session.scalar(select(func.count()).where(column == person.id)) == 1
    with pytest.raises(StaffConflict, match="есть история работы, поэтому стереть его нельзя"):
        remove_employee(person.id, ACTOR, NOW, shop.identity(), actor_level="superadmin")
