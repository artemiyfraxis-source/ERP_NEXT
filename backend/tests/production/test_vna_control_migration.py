"""0274_vna_control_standard on SQLite and, opt-in (`ERP_TEST_POSTGRES_URL`, CI job migrations-pg), on PostgreSQL.

The migration keeps every row; the database refuses a second control adapter, an appointment to anything but a VNA, a
foreign curve, a curve without this VNA's passed kit check or without an appointment in force, a change of use nobody
explained, a passed check annulled and a record rewritten afterwards — one case per rule, on plain rows of the tables exactly as the migration made
them (reflected, so a later migration cannot break these tests). Every case runs in a transaction that is rolled back."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import UUID, uuid4

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import MetaData, create_engine, event, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.db_integrity import take_snapshot
from tests.migrations.check_seeded_downgrade import evidence
from tests.migrations.seed_any_revision import seed
from tests.production.test_vna_control_infrastructure import NO_WMI, NOW, Stand

REVISION = "0274_vna_control_standard"
STANDARDS, USES, CURVES, ANNULMENTS = ("production_vna_control_standards", "production_vna_control_uses",
                                       "production_vna_reference_curves", "production_vna_check_annulments")
JOURNAL, ITEMS, FILES, SESSIONS = ("production_vna_checks", "production_vna_bench_items", "production_instrument_files",
                                   "production_vna_sessions")
CARDS = "production_instruments"
NEW, TOUCHED = (STANDARDS, USES, CURVES, ANNULMENTS), (JOURNAL, ITEMS, SESSIONS, CARDS)
GUARDED = (*NEW, JOURNAL, ITEMS)
USE_KEY = "fk_vna_control_standards_use"   # checked at COMMIT: the appointment and its history point at each other
AT = datetime(2026, 12, 22, 9, tzinfo=timezone.utc)
RETIRED = dict(retired_at=AT, retired_by="@user", retired_by_name="Контролёр", retired_reason="куплен второй переход",
               in_force=None, vna_app=None)
SUPERSEDED = dict(superseded_at=AT, superseded_by="@user", superseded_by_name="Контролёр", in_force=None)
# The columns a row may still change: it is closed, or its use moves on.
MOVING = {STANDARDS: {*RETIRED, "version", "stand_use"}, CURVES: {*SUPERSEDED}}
KEPT = {STANDARDS: "Назначение контрольного перехода не переписывают",
        USES: "История применения контрольного перехода не меняется и не удаляется",
        CURVES: "Эталонную кривую не переписывают и не удаляют",
        ANNULMENTS: "Запись об аннулированной проверке ВАЦ не меняется и не удаляется",
        JOURNAL: "Журнал проверок ВАЦ только дополняется: запись не меняется и не удаляется"}
STAYS = {**KEPT, STANDARDS: "Назначение контрольного перехода не удаляется: его закрывают",
         ITEMS: "Подключение проверки ВАЦ не удаляется"}
OTHER = {bool: False, float: 0.5, str: "иначе", datetime: datetime(2026, 12, 23, tzinfo=timezone.utc)}
# What each kind of journal row must hold; the verdict follows the numbers (0195, 0221).
PASSED = {"session": {}, "kit_standards": dict(standard_inventory="СИ.003", kit_ratio=0.5),
          "control_standard": dict(standard_inventory="ВО.004", vswr_dev=0.004, vswr_limit=0.015, s21_dev_db=0.01,
                                   s21_limit_db=0.1)}
FAILED = {"session": dict(confidence_passed=False, confidence_tx_dev_db=0.5), "kit_standards": dict(kit_ratio=1.3),
          "control_standard": dict(vswr_dev=0.03)}


def _config(url: str) -> Config:
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def _parent() -> str:
    """The revision before 0274: read, not written here — the order of the day's merges moves it."""
    return ScriptDirectory.from_config(_config("sqlite://")).get_revision(REVISION).down_revision


class Bench:
    """A VNA stand in the tables: two VNAs, the adapters and their files, a session with its commands, the journal."""

    def __init__(self, url: str, engine, empty: Path | None):
        self.url, self.engine, self.empty = url, engine, empty   # `empty` — SQLite: the same database before the seeder
        self.postgresql = engine.dialect.name == "postgresql"
        self.versions = iter(range(10, 10_000))   # UNIQUE (session_id, expected_version)
        self.ids = {"nobody": self.new()}
        self.reflect()

    def reflect(self) -> None:
        metadata = MetaData()
        metadata.reflect(bind=self.engine)
        self.tables = metadata.tables

    def new(self):
        return uuid4() if self.postgresql else uuid4().hex

    def named(self, values: dict) -> dict:
        """«@name» stands for the id of a row made earlier."""
        return {name: self.ids[value[1:]] if isinstance(value, str) and value.startswith("@") else value
                for name, value in values.items()}

    def insert(self, connection, table: str, **values):
        row = self.named({"id": self.new(), **values})
        connection.execute(self.tables[table].insert(), [row])
        return row["id"]

    def update(self, connection, table: str, key: str, **values) -> None:
        rows = self.tables[table]
        connection.execute(rows.update().where(rows.c.id == self.ids[key]).values(**self.named(values)))

    def card(self, connection, number: str, **changes):
        measuring = number.startswith("СИ")
        return self.insert(connection, CARDS, **{**dict(
            version=1, inventory_number=number, name=f"Карточка {number}", instrument_type="Оснастка",
            kind="Средство измерений" if measuring else "Принадлежность", category="СИ" if measuring else "ВО",
            vna_app="S2VNA" if measuring else "",
            status="Поверка не подтверждена" if measuring else "Действует", serial_number=f"N-{number}"), **changes})

    def file(self, connection, card: str, **changes):
        return self.insert(connection, FILES, **{**dict(
            instrument_id=card, kind="Прочее", file_name="Замер ВАЦ S50180, АКМ, 22.12.2026.s2p", content=b"# HZ S RI R 50",
            uploaded_at=AT, measured_local=datetime(2026, 12, 22, 10), uploaded_by="@user", is_reference=False), **changes})

    def check(self, connection, kind: str, vna: str = "@vna", *, passed: bool = True, **changes):
        return self.insert(connection, JOURNAL, **{**dict(
            instrument_id=vna, kind=kind, passed=passed, performed_at=AT, recorded_at=AT, source=f"vna-{uuid4()}",
            payload_hash="0" * 64, operator="", actor="Контролёр", calibration_id="", acm_serial="", profile="",
            reference="", note=""), **PASSED[kind], **({} if passed else FAILED[kind]), **changes})

    def item(self, connection, **changes):
        command_id = self.insert(connection, "production_vna_commands", session_id="@session",
                                 expected_version=next(self.versions), expected_step=0, op="capture", args={},
                                 status="done", result={}, result_hash="", created_at=AT)
        artifact_id = self.insert(connection, "production_vna_artifacts", session_id="@session", command_id=command_id,
                                  file_name="trace.s2p", content=b"1", sha256="a" * 64, evidence={}, created_at=AT)
        return self.insert(connection, ITEMS, **{**dict(
            session_id="@session", command_id=command_id, artifact_id=artifact_id, run_id=self.new(), group_id=self.new(),
            connection_no=1, kind="control_standard", target="dut", instrument_id="@adapter", result={},
            created_at=AT), **changes})

    def standard(self, connection, *, history: bool = True, **changes):
        """An appointment with the row of its first use."""
        values = {**dict(version=1, vna_id="@vna", adapter_id="@adapter", stand_use="shared", appointed_at=AT,
                         appointed_by="@user", appointed_by_name="Контролёр", reason="СТО ФРАК-002, табл. 3"), **changes}
        standard_id = self.insert(connection, STANDARDS, **values)
        if history:
            self.use(connection, standard_id=standard_id, version=values["version"], stand_use=values["stand_use"])
        return standard_id

    def use(self, connection, **changes):
        row = self.named({**dict(standard_id="@standard", version=2, stand_use="control_only", set_at=AT, set_by="@user",
                                 set_by_name="Контролёр", reason="куплен второй переход"), **changes})
        connection.execute(self.tables[USES].insert(), [row])

    def annulment(self, connection, **changes):
        """Of the failed monthly check; that it is a failed one comes from the database."""
        row = self.named({**dict(check_id="@kit_failed", instrument_id="@vna", kind="kit_standards", annulled_at=AT,
                                 annulled_by="@user", annulled_by_name="Руководитель", reason="мера была грязной"), **changes})
        connection.execute(self.tables[ANNULMENTS].insert(), [row])

    def curve(self, connection, **changes):
        """A valid curve of `@standard`: its constant columns come from the database."""
        return self.insert(connection, CURVES, **{**dict(
            standard_id="@standard", vna_id="@vna", adapter_id="@adapter", file_id="@file", file_sha256="b" * 64,
            port1_connector="3.5mm вилка, штырь", port1_card_id="@port1", port2_connector="3.5mm вилка, штырь",
            port2_card_id="@port2", session_id="@session", calibration_check_id="@calibration", kit_check_id="@kit",
            vswr_dev=0.004, vswr_limit=0.015, s21_dev_db=0.02, s21_limit_db=0.1, reason="первая кривая", taken_at=AT,
            taken_by="@user", taken_by_name="Контролёр"), **changes})

    @contextmanager
    def attempt(self, *, standard: bool = False, curve: bool = False):
        """A transaction that is always rolled back; `standard` / `curve` — with an appointment (and its curve) in force."""
        with self.engine.connect() as connection:
            transaction = connection.begin()
            try:
                if self.postgresql:   # the application's keys are checked at COMMIT (migrations/env.py)
                    connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
                    connection.execute(text(f"SET CONSTRAINTS {USE_KEY} DEFERRED"))
                if standard or curve:
                    self.ids["standard"] = self.standard(connection)
                if curve:
                    self.ids["curve"] = self.curve(connection)
                yield connection
            finally:
                transaction.rollback()

    @contextmanager
    def refused(self, constraint: str):
        with pytest.raises(IntegrityError) as caught:
            yield
        if self.postgresql:
            assert caught.value.orig.diag.constraint_name == constraint
        else:   # SQLite names a CHECK, the columns of a UNIQUE, and nothing for a key
            expected = "FOREIGN KEY constraint failed" if "fk" in constraint else SQLITE_UNIQUE.get(constraint, constraint)
            assert expected in str(caught.value.orig)

    def commit(self, connection) -> None:
        """What COMMIT checks. PostgreSQL checks it here and now; on SQLite this is the COMMIT itself."""
        if self.postgresql:
            connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        else:
            connection.exec_driver_sql("COMMIT")

    @contextmanager
    def rewritten(self, table: str, words: dict = KEPT):
        """The refusal of a trigger: the row is a record."""
        with pytest.raises(DBAPIError, match=words[table]):
            yield

    def deleted(self, table: str):
        """The same for a row, or a whole table, that somebody wants gone."""
        return self.rewritten(table, STAYS)

    def another(self, column):
        """A value of the column's type that no row here has."""
        kind = column.type.python_type
        return self.new() if kind is UUID else OTHER[kind]

    @contextmanager
    def records_open(self, connection):
        """For the clean-up after a committed case: nothing else may delete these records."""
        kept = (*GUARDED, "production_vna_artifacts")   # the last one — by 0273
        if self.postgresql:
            for table in kept:
                connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
            yield
            self.commit(connection)   # no ALTER TABLE over keys still waiting for COMMIT
            for table in kept:
                connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
            return
        triggers = connection.exec_driver_sql(
            f"SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN {kept}").all()
        for name, _sql in triggers:
            connection.exec_driver_sql(f"DROP TRIGGER {name}")
        yield
        for _name, sql in triggers:
            connection.exec_driver_sql(sql)

    def rows(self, table: str) -> dict:
        with self.engine.connect() as connection:
            found = connection.execute(select(self.tables[table])).mappings()
            return {row["id"]: dict(row) for row in found}

    def definitions(self) -> dict:
        """The triggers of the whole database with their texts, in PostgreSQL also whether each is on; there also every
        constraint of the touched tables as it prints it, and the functions."""
        if not self.postgresql:
            with self.engine.connect() as connection:
                return dict(triggers=dict(connection.exec_driver_sql(
                    "SELECT name, sql FROM sqlite_master WHERE type = 'trigger'").all()))
        with self.engine.connect() as connection:
            return dict(
                triggers={name: (enabled, text_) for name, enabled, text_ in connection.execute(text(
                    "SELECT t.tgname, t.tgenabled, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
                    "WHERE NOT t.tgisinternal AND c.relnamespace = current_schema()::regnamespace"))},
                constraints=connection.execute(text(
                    "SELECT t.relname, c.conname, pg_get_constraintdef(c.oid), c.convalidated FROM pg_constraint c "
                    "JOIN pg_class t ON t.oid = c.conrelid WHERE t.relnamespace = current_schema()::regnamespace "
                    "AND t.relname = ANY(:tables) ORDER BY 1, 2"), {"tables": list(TOUCHED)}).all(),
                functions=connection.execute(text(
                    "SELECT proname FROM pg_proc WHERE pronamespace = current_schema()::regnamespace ORDER BY 1")).all())


IN_FORCE = {"uq_vna_control_standards_vna_active": f"{STANDARDS}.vna_id",
            "uq_vna_control_standards_adapter_active": f"{STANDARDS}.adapter_id",
            "uq_vna_reference_curves_active": f"{CURVES}.standard_id"}
SQLITE_UNIQUE = {**IN_FORCE, f"{USES}_pkey": f"{USES}.standard_id, {USES}.version",
                 f"{ANNULMENTS}_pkey": f"{ANNULMENTS}.check_id"}


@contextmanager
def _database(kind: str, tmp_path_factory):
    if kind == "sqlite":
        path = tmp_path_factory.mktemp("vna-control") / "erp.db"
        url = f"sqlite+pysqlite:///{path.as_posix()}"
        engine = create_engine(url, poolclass=NullPool)
        event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys = ON"))
        try:
            yield url, engine, path
        finally:
            engine.dispose()
        return
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL migration not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_vna_control_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(hide_password=False)
    engine = create_engine(scoped, poolclass=NullPool)
    try:
        yield scoped, engine, None
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture(scope="module", params=["sqlite", "postgresql"])
def bench(request, tmp_path_factory):
    """The stand before 0274 — every other table seeded, the journal with weekly rows that know no curve — then upgraded."""
    with pytest.MonkeyPatch.context() as patch, _database(request.param, tmp_path_factory) as (url, engine, path):
        patch.delenv("ERP_DATABASE_URL", raising=False)
        parent = _parent()
        command.upgrade(_config(url), parent)
        empty = None
        if path is not None:
            empty = path.with_name("empty.db")
            shutil.copyfile(path, empty)
        seed(engine, rows=2)
        stand = Bench(url, engine, empty)
        stand.parent = parent
        with engine.begin() as connection:
            ids = stand.ids
            ids["user"] = connection.execute(select(stand.tables["identity_users"].c.id).limit(1)).scalar_one()
            ids["vna"], ids["vna2"] = stand.card(connection, "СИ.902"), stand.card(connection, "СИ.901")
            ids["meter"] = stand.card(connection, "СИ.903", vna_app="")
            ids["arinst"] = stand.card(connection, "СИ.904", vna_app="Arinst VL")
            for name, number in (("port1", "ВО.901"), ("port2", "ВО.902"), ("other", "ВО.903"), ("adapter", "ВО.904")):
                ids[name] = stand.card(connection, number)
            ids["file"] = stand.file(connection, "@adapter", is_reference=True)
            ids["other_file"] = stand.file(connection, "@other")
            for name, vna in (("session", "@vna"), ("session_vna2", "@vna2")):
                ids[name] = stand.insert(
                    connection, SESSIONS, state="recorded", version=1, step=0, operator_id="@user", machine_id="pc-1",
                    instrument_id=vna, instrument_serial="10000001", purpose="bench", snapshot={}, steps=[],
                    created_at=AT, updated_at=AT)
            for name, kind, vna, passed in (
                    ("calibration", "session", "@vna", True), ("calibration_failed", "session", "@vna", False),
                    ("calibration_vna2", "session", "@vna2", True), ("kit", "kit_standards", "@vna", True),
                    ("kit_failed", "kit_standards", "@vna", False), ("kit_vna2", "kit_standards", "@vna2", True),
                    ("weekly", "control_standard", "@vna", True), ("weekly_failed", "control_standard", "@vna", False)):
                ids[name] = stand.check(connection, kind, vna, passed=passed)
            stand.item(connection)
            stand.item(connection, kind="instrument", recorded_file_id="@file", recorded_at=AT)
        stand.before = dict(snapshot=take_snapshot(engine), evidence=evidence(engine), definitions=stand.definitions(),
                            **{table: stand.rows(table) for table in (*TOUCHED, FILES)})
        command.upgrade(_config(url), REVISION)
        stand.reflect()
        yield stand


def test_the_migration_keeps_every_row_and_invents_no_curve(bench):
    after = take_snapshot(bench.engine)
    assert after["tables"] == {**bench.before["snapshot"]["tables"], **dict.fromkeys(NEW, 0)}
    assert {key: after["counts"][key] for key in bench.before["snapshot"]["counts"]} == bench.before["snapshot"]["counts"]
    assert not any(count for key, count in after["counts"].items() if key.startswith("fk_"))   # no orphan, every key checked
    assert bench.rows(JOURNAL) == {key: {**row, "reference_id": None} for key, row in bench.before[JOURNAL].items()}
    assert bench.rows(ITEMS) == bench.before[ITEMS] and bench.rows(SESSIONS) == bench.before[SESSIONS]
    assert bench.rows(FILES) == bench.before[FILES]   # the old mark stays where it was


def test_a_control_adapter_its_curves_and_the_weekly_check_are_stored(bench):
    with bench.attempt(curve=True) as connection:
        curves = bench.tables[CURVES]
        row = connection.execute(select(curves).where(curves.c.id == bench.ids["curve"])).mappings().one()
        assert (row["kit_check_kind"], row["calibration_check_kind"], row["checks_passed"], row["in_force"]) == (
            "kit_standards", "session", True, True)
        bench.check(connection, "control_standard", reference_id="@curve")
        bench.check(connection, "control_standard", passed=False, reference_id="@curve")
        # Another use of the same adapter: the appointment and its curve stay, the decision is one more row.
        bench.update(connection, STANDARDS, "standard", version=2, stand_use="control_only")
        bench.use(connection)
        # The history: a new curve once the old one gave way, a new adapter once the old one is retired.
        bench.curve(connection, **SUPERSEDED)
        bench.update(connection, CURVES, "curve", **SUPERSEDED)
        bench.ids["curve"] = bench.curve(connection)
        bench.update(connection, CURVES, "curve", **SUPERSEDED)
        bench.update(connection, STANDARDS, "standard", **RETIRED)
        bench.standard(connection, adapter_id="@other", stand_use="control_only")
        bench.standard(connection, vna_id="@vna2")   # the freed adapter may check another VNA
        if bench.postgresql:
            bench.commit(connection)   # the last word of the deferred key; SQLite would really store the rows


@pytest.mark.parametrize(("constraint", "changes"), [
    ("ck_vna_control_standards_version", dict(version=0)),
    ("ck_vna_control_standards_use", dict(stand_use="stand")),
    ("ck_vna_control_standards_pair", dict(adapter_id="@vna")),
    ("ck_vna_control_standards_appointed", dict(appointed_by_name=" ")),
    ("ck_vna_control_standards_appointed", dict(reason="")),
    *(("ck_vna_control_standards_retired", {**RETIRED, name: None}) for name in RETIRED if RETIRED[name] is not None),
    ("ck_vna_control_standards_retired", {**RETIRED, "retired_by_name": " "}),
    ("ck_vna_control_standards_retired", {**RETIRED, "retired_reason": " "}),
    ("ck_vna_control_standards_retired", {**RETIRED, "in_force": True, "vna_app": "S2VNA"}),   # closed and still in force
    ("ck_vna_control_standards_retired", dict(in_force=None, vna_app=None)),   # neither closed nor in force
    ("ck_vna_control_standards_retired", dict(in_force=False)),
    ("ck_vna_control_standards_vna", dict(vna_app=None)),                   # in force and not said to be a VNA
    ("ck_vna_control_standards_vna", dict(vna_id="@arinst", vna_app="Arinst VL")),
    ("ck_vna_control_standards_vna", {**RETIRED, "vna_app": "S2VNA"}),
    *(("fk_vna_control_standards_vna", dict(vna_id=f"@{card}")) for card in ("meter", "arinst", "other")),   # no such VNA
    (f"{STANDARDS}_vna_id_fkey", {**RETIRED, "vna_id": "@nobody"}),
    *((f"{STANDARDS}_{name}_fkey", {name: "@nobody"}) for name in ("adapter_id", "appointed_by")),
    (f"{STANDARDS}_retired_by_fkey", {**RETIRED, "retired_by": "@nobody"}),
])
def test_an_appointment_that_breaks_a_rule_is_refused(bench, constraint, changes):
    with bench.attempt() as connection, bench.refused(constraint):
        bench.standard(connection, history=False, **changes)


@pytest.mark.parametrize(("constraint", "changes"), [
    ("ck_vna_control_uses_version", dict(version=0)),
    ("ck_vna_control_uses_use", dict(stand_use="stand")),
    ("ck_vna_control_uses_set", dict(set_by_name=" ")),
    ("ck_vna_control_uses_set", dict(reason="")),
    (f"{USES}_pkey", dict(version=1)),   # a decision is not written twice
    (f"{USES}_standard_id_fkey", dict(standard_id="@nobody")),
    (f"{USES}_set_by_fkey", dict(set_by="@nobody")),
])
def test_a_decision_about_the_use_that_breaks_a_rule_is_refused(bench, constraint, changes):
    with bench.attempt(standard=True) as connection:
        bench.update(connection, STANDARDS, "standard", version=2, stand_use="control_only")
        with bench.refused(constraint):
            bench.use(connection, **changes)


@pytest.mark.parametrize("unexplained", ["new", "version", "other"])
def test_the_use_never_changes_without_the_row_that_explains_it(bench, unexplained):
    with bench.attempt() as connection, bench.refused(USE_KEY):
        if unexplained == "new":
            bench.standard(connection, history=False)
        else:
            bench.ids["standard"] = bench.standard(connection)
            bench.update(connection, STANDARDS, "standard", version=2,
                         **(dict(stand_use="control_only") if unexplained == "other" else {}))
        if unexplained == "other":
            bench.use(connection, stand_use="shared")   # the row says another use
        bench.commit(connection)


def test_the_history_never_runs_ahead_of_the_use(bench):
    """«Only for the check» in the history while «on the stand too» is in force — and no next decision could be written."""
    with bench.attempt(standard=True) as connection, pytest.raises(DBAPIError, match="появляется только вместе с его сменой"):
        bench.use(connection)


@pytest.mark.parametrize("statement", ["UPDATE {} SET reason = 'иначе'", "DELETE FROM {}"])
def test_the_history_of_the_use_is_never_rewritten(bench, statement):
    with bench.attempt(standard=True) as connection, bench.rewritten(USES):
        connection.execute(text(statement.format(USES)))


@pytest.mark.parametrize("closed", [{}, RETIRED], ids=["in force", "closed"])
def test_an_appointment_is_never_deleted(bench, closed):
    with bench.attempt() as connection:
        bench.standard(connection, **closed)
        with bench.deleted(STANDARDS):
            connection.execute(bench.tables[STANDARDS].delete())


@pytest.mark.parametrize("back", [
    f"UPDATE {STANDARDS} SET version=1, stand_use='shared'",   # its old row of history is there: the key alone lets it
    f"UPDATE {STANDARDS} SET version=1",
    f"UPDATE {STANDARDS} SET stand_use='shared'",              # another use without the next version
    f"UPDATE {STANDARDS} SET version=4, stand_use='shared'",
])
def test_the_use_only_moves_on_with_the_next_version(bench, back):
    with bench.attempt(standard=True) as connection:
        bench.update(connection, STANDARDS, "standard", version=2, stand_use="control_only")
        bench.use(connection)
        with bench.rewritten(STANDARDS):
            connection.execute(text(back))


@pytest.mark.parametrize("table", [STANDARDS, CURVES])
def test_what_an_appointment_and_a_curve_say_is_never_rewritten(bench, table):
    """Column by column, so a column added to the table and forgotten in its trigger is found here."""
    rows = bench.tables[table]
    for column in rows.columns:
        if column.name not in MOVING[table]:
            with bench.attempt(curve=True) as connection, bench.rewritten(table):
                connection.execute(rows.update().values({column.name: bench.another(column)}))


@pytest.mark.parametrize("changes", ["reopened", "reworded"])
@pytest.mark.parametrize(("table", "closed", "words"), [(STANDARDS, RETIRED, "retired_reason"),
                                                        (CURVES, SUPERSEDED, "superseded_by_name")])
def test_a_closed_appointment_or_curve_stays_closed_as_it_was(bench, table, closed, words, changes):
    """Opened again, it would lose who closed it, when and why."""
    opened = {**dict.fromkeys(closed), "in_force": True, **({"vna_app": "S2VNA"} if table == STANDARDS else {})}
    with bench.attempt() as connection:
        bench.ids["standard"] = bench.standard(connection, **RETIRED)
        bench.ids["curve"] = bench.curve(connection, **SUPERSEDED)
        with bench.rewritten(table):
            bench.update(connection, table, "standard" if table == STANDARDS else "curve",
                         **(opened if changes == "reopened" else {words: "иначе"}))


def test_a_curve_is_never_deleted(bench):
    with bench.attempt(curve=True) as connection, bench.rewritten(CURVES):
        connection.execute(bench.tables[CURVES].delete())


def test_the_card_stays_a_vna_while_its_control_adapter_is_in_force(bench):
    with bench.attempt(standard=True) as connection, bench.refused("fk_vna_control_standards_vna"):
        bench.update(connection, CARDS, "vna", vna_app="")
    with bench.attempt(standard=True) as connection:
        bench.update(connection, STANDARDS, "standard", **RETIRED)
        bench.update(connection, CARDS, "vna", vna_app="")   # the history does not hold the card


@pytest.mark.parametrize(("constraint", "changes"), [
    ("uq_vna_control_standards_vna_active", dict(adapter_id="@other")),     # a second control adapter of one VNA
    ("uq_vna_control_standards_adapter_active", dict(vna_id="@vna2")),      # one adapter for two VNAs
])
def test_a_second_appointment_in_force_is_refused(bench, constraint, changes):
    with bench.attempt(standard=True) as connection, bench.refused(constraint):
        bench.standard(connection, **changes)


@pytest.mark.parametrize(("constraint", "changes"), [
    # A foreign curve: another card's file, another adapter or VNA than the appointed ones.
    ("fk_vna_reference_curves_file", dict(file_id="@other_file")),
    ("fk_vna_reference_curves_standard", dict(adapter_id="@other", file_id="@other_file")),
    ("fk_vna_reference_curves_standard", dict(vna_id="@vna2", kit_check_id="@kit_vna2",
                                               calibration_check_id="@calibration_vna2")),
    ("fk_vna_reference_curves_session", dict(session_id="@session_vna2")),   # measured on another VNA
    ("fk_vna_reference_curves_session", dict(session_id="@nobody")),
    # No passed monthly check of this VNA.
    ("fk_vna_reference_curves_kit_check", dict(kit_check_id="@nobody")),
    ("fk_vna_reference_curves_kit_check", dict(kit_check_id="@kit_failed")),
    ("fk_vna_reference_curves_kit_check", dict(kit_check_id="@kit_vna2")),
    ("fk_vna_reference_curves_kit_check", dict(kit_check_id="@weekly")),
    ("ck_vna_reference_curves_checks", dict(kit_check_id="@weekly", kit_check_kind="control_standard")),
    ("ck_vna_reference_curves_checks", dict(kit_check_id="@kit_failed", checks_passed=False)),
    # Not under a passed calibration of this VNA.
    ("fk_vna_reference_curves_calibration_check", dict(calibration_check_id="@nobody")),
    ("fk_vna_reference_curves_calibration_check", dict(calibration_check_id="@calibration_failed")),
    ("fk_vna_reference_curves_calibration_check", dict(calibration_check_id="@calibration_vna2")),
    ("ck_vna_reference_curves_checks", dict(calibration_check_id="@kit", calibration_check_kind="kit_standards")),
    *((f"{CURVES}_{name}_fkey", {name: "@nobody"}) for name in ("port1_card_id", "port2_card_id", "taken_by")),
    (f"{CURVES}_superseded_by_fkey", {**SUPERSEDED, "superseded_by": "@nobody"}),
    # Two connections that disagree, or numbers that prove nothing.
    ("ck_vna_reference_curves_agreement", dict(vswr_dev=0.0151)),
    ("ck_vna_reference_curves_agreement", dict(s21_dev_db=0.101)),
    ("ck_vna_reference_curves_agreement", dict(vswr_dev=-0.001)),
    ("ck_vna_reference_curves_agreement", dict(s21_dev_db=-0.001)),
    ("ck_vna_reference_curves_agreement", dict(vswr_dev=0, vswr_limit=0)),
    ("ck_vna_reference_curves_agreement", dict(s21_dev_db=0, s21_limit_db=0)),
    ("ck_vna_reference_curves_agreement", dict(vswr_limit=float("inf"))),
    ("ck_vna_reference_curves_agreement", dict(s21_limit_db=float("inf"))),
    # The planes: a connector each, two different cards, never the control adapter itself.
    ("ck_vna_reference_curves_ports", dict(port1_connector=" ")),
    ("ck_vna_reference_curves_ports", dict(port2_connector="")),
    ("ck_vna_reference_curves_ports", dict(port2_card_id="@port1")),
    ("ck_vna_reference_curves_ports", dict(port1_card_id="@adapter")),
    ("ck_vna_reference_curves_ports", dict(port2_card_id="@adapter")),
    ("ck_vna_reference_curves_hash", dict(file_sha256="b" * 63)),
    ("ck_vna_reference_curves_taken", dict(taken_by_name=" ")),
    ("ck_vna_reference_curves_taken", dict(reason=" ")),
    *(("ck_vna_reference_curves_superseded", {**SUPERSEDED, name: None}) for name in SUPERSEDED if SUPERSEDED[name] is not None),
    ("ck_vna_reference_curves_superseded", {**SUPERSEDED, "superseded_by_name": " "}),
    ("ck_vna_reference_curves_superseded", {**SUPERSEDED, "in_force": True}),
    ("ck_vna_reference_curves_superseded", dict(in_force=None)),
    ("ck_vna_reference_curves_superseded", dict(in_force=False)),
])
def test_a_curve_that_is_foreign_or_unproven_is_refused(bench, constraint, changes):
    with bench.attempt(standard=True) as connection, bench.refused(constraint):
        bench.curve(connection, **changes)


@pytest.mark.parametrize("name", ["vswr_limit", "s21_limit_db"])
def test_not_a_number_is_no_limit(bench, name):
    """PostgreSQL: any number <= NaN. SQLite stores NaN as NULL."""
    with bench.attempt(standard=True) as connection, pytest.raises(IntegrityError):
        bench.curve(connection, **{name: float("nan")})


def test_a_second_curve_in_force_is_refused(bench):
    with bench.attempt(curve=True) as connection, bench.refused("uq_vna_reference_curves_active"):
        bench.curve(connection)


def test_a_curve_in_force_needs_an_appointment_in_force(bench):
    """From both sides: a curve for an appointment already closed, and an appointment closed over its curve."""
    with bench.attempt() as connection:
        bench.ids["standard"] = bench.standard(connection, **RETIRED)
        bench.curve(connection, **SUPERSEDED)   # history of a closed appointment
        with bench.refused("fk_vna_reference_curves_in_force"):
            bench.curve(connection)
    with bench.attempt(curve=True) as connection, bench.refused("fk_vna_reference_curves_in_force"):
        bench.update(connection, STANDARDS, "standard", **RETIRED)


@pytest.mark.parametrize(("constraint", "kind", "changes"), [
    ("ck_vna_check_reference", "control_standard", {}),                              # weekly without its curve
    ("ck_vna_check_reference", "kit_standards", dict(reference_id="@curve")),        # any other kind with one
    ("ck_vna_check_reference", "session", dict(reference_id="@curve")),
    ("fk_vna_check_reference", "control_standard", dict(reference_id="@curve", instrument_id="@vna2")),   # another VNA's
])
def test_a_weekly_row_and_only_it_names_a_curve_of_its_own_vna(bench, constraint, kind, changes):
    with bench.attempt(curve=True) as connection, bench.refused(constraint):
        bench.check(connection, kind, **changes)


def test_what_a_curve_rests_on_cannot_be_taken_away(bench):
    """Its kit check and its calibration are of the journal, where nothing is rewritten; the rest its keys hold."""
    files, sessions, items = (bench.tables[name] for name in (FILES, SESSIONS, ITEMS))
    for statement, constraint in (
            (sessions.update().where(sessions.c.id == bench.ids["session"]).values(instrument_id=bench.ids["vna2"]),
             "fk_vna_reference_curves_session"),
            (files.delete().where(files.c.id == bench.ids["file"]), "fk_vna_reference_curves_file")):
        with bench.attempt(curve=True) as connection:
            # The instrument item recorded the same file: only the curve is asked here. It is of no check, so it may go.
            assert connection.execute(items.delete().where(items.c.kind == "instrument")).rowcount >= 1
            with bench.refused(constraint):
                connection.execute(statement)


CHECKS = ("calibration", "calibration_failed", "kit", "kit_failed", "weekly", "weekly_failed")


@pytest.mark.parametrize("check", CHECKS)
def test_a_check_is_written_once_with_its_verdict(bench, check):
    """By hand, whatever is said for it and column by column, so that a new column cannot be forgotten; and nothing leaves the journal."""
    journal = bench.tables[JOURNAL]
    one = journal.c.id == bench.ids[check]
    with bench.engine.connect() as connection:
        was = connection.execute(select(journal).where(one)).mappings().one()
    better = dict(passed=True, kit_ratio=0.5) if check.startswith("kit") else dict(passed=True, vswr_dev=0.004)
    for values in (better, dict(passed=not was["passed"]), dict(passed=was["passed"]), dict(note="исправлено"),
                   *({column.name: bench.another(column)} for column in journal.columns)):
        with bench.attempt() as connection, bench.rewritten(JOURNAL):
            connection.execute(journal.update().where(one).values(values))
    with bench.attempt() as connection, bench.deleted(JOURNAL):
        connection.execute(journal.delete().where(one))
    with bench.engine.connect() as connection:
        assert connection.execute(select(journal).where(one)).mappings().one() == was


@pytest.mark.parametrize(("kind", "made"), [
    ("control_standard", {}), ("kit_standards", dict(target="thru", standard="THRU", instrument_id="@other")),
    ("flex", dict(target="thru", instrument_id=None)), ("load", dict(target="port1", instrument_id=None))])
def test_a_connection_of_a_check_stays_and_a_measurement_does_not_hold(bench, kind, made):
    """The verdict and the abandoned check are written by them. What is measured there otherwise the guard leaves alone, and
    the bench goes on writing to its own rows."""
    items = bench.tables[ITEMS]
    with bench.attempt() as connection:
        item, measured = bench.item(connection, kind=kind, **made), bench.item(connection, kind="instrument", instrument_id="@other")
        assert connection.execute(items.update().where(items.c.id == item).values(verdict="pass", result={"again": True})).rowcount == 1
        assert connection.execute(items.delete().where(items.c.id == measured)).rowcount == 1
        with bench.deleted(ITEMS):
            connection.execute(items.delete().where(items.c.id == item))


@pytest.mark.parametrize("table", GUARDED)
def test_none_of_the_records_is_emptied_at_once(bench, table):
    """No row trigger sees a TRUNCATE: it has its own, and it answers on an empty table too — four of these are empty here.
    SQLite has no such command; there it is a DELETE without WHERE."""
    if bench.postgresql:
        with bench.attempt() as connection, bench.deleted(table):
            connection.execute(text(f"TRUNCATE {table} CASCADE"))
        return
    with bench.attempt(curve=True) as connection:
        bench.annulment(connection)
        with bench.deleted(table):
            connection.execute(text(f"DELETE FROM {table}"))


@pytest.mark.parametrize("parent", [CARDS, "identity_users"])
@pytest.mark.parametrize("table", GUARDED)
def test_a_truncated_parent_does_not_take_the_records_along(bench, table, parent):
    """TRUNCATE … CASCADE follows every key, not only the cascading ones. Each table answers for itself: the others are
    switched off for the length of the attempt."""
    if not bench.postgresql:
        pytest.skip("SQLite has no TRUNCATE")
    with bench.attempt() as connection:
        for other in connection.execute(text(
                "SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE NOT t.tgisinternal "
                "AND c.relnamespace = current_schema()::regnamespace AND c.relname <> :table"), {"table": table}).scalars().all():
            connection.execute(text(f"ALTER TABLE {other} DISABLE TRIGGER USER"))
        with bench.deleted(table):
            connection.execute(text(f"TRUNCATE {parent} CASCADE"))


def test_no_key_of_the_records_takes_them_along(bench):
    """No silent cascade: a card, a session, a file or a person these rows name cannot be deleted from under them."""
    look = inspect(bench.engine)
    for table in GUARDED:
        keys = {key["name"]: (key["options"].get("ondelete") or "NO ACTION").upper() for key in look.get_foreign_keys(table)}
        assert keys and set(keys.values()) <= {"RESTRICT", "NO ACTION"}, (table, keys)


def _own_triggers(postgresql: bool) -> set[str]:
    return ({f"{table}_no_update" for table in KEPT} | {f"{table}_no_delete" for table in GUARDED} | {f"{USES}_not_ahead"}
            | ({f"{table}_no_truncate" for table in GUARDED} if postgresql else set()))


def test_the_migration_adds_exactly_its_own_guards(bench):
    """The rehearsal and the release count them: PostgreSQL — the 42 of 0273 as they were and 18 more."""
    before, after = bench.before["definitions"]["triggers"], bench.definitions()["triggers"]
    own = after.keys() - before.keys()
    assert own == _own_triggers(bench.postgresql) and len(own) == (18 if bench.postgresql else 12)
    assert {name: after[name] for name in before} == before   # none of the older ones is lost, changed or switched off
    if bench.postgresql:
        refusals = {name for name, (enabled, words) in after.items() if enabled == "O" and "evidence_row_refuse" in words}
        assert (len(refusals & before.keys()), len(refusals & own)) == (42, 17)


def test_a_failed_weekly_or_monthly_check_is_annulled_once(bench):
    with bench.attempt() as connection:
        bench.annulment(connection)
        bench.annulment(connection, check_id="@weekly_failed", kind="control_standard")   # a row older than 0274 too
        assert connection.execute(select(bench.tables[ANNULMENTS].c.check_passed)).scalars().all() == [False, False]
        with bench.refused(f"{ANNULMENTS}_pkey"):
            bench.annulment(connection, reason="ещё раз")


@pytest.mark.parametrize(("constraint", "changes"), [
    ("fk_vna_check_annulments_check", dict(check_id="@kit")),                              # a passed check
    ("ck_vna_check_annulments_check", dict(check_id="@kit", check_passed=True)),           # and said to be one
    ("ck_vna_check_annulments_check", dict(check_id="@calibration_failed", kind="session")),   # stops nothing: no need
    ("fk_vna_check_annulments_check", dict(kind="control_standard")),                      # another kind than the check's own
    ("fk_vna_check_annulments_check", dict(instrument_id="@vna2")),                        # another VNA
    ("fk_vna_check_annulments_check", dict(check_id="@nobody")),
    ("ck_vna_check_annulments_annulled", dict(reason=" ")),
    ("ck_vna_check_annulments_annulled", dict(annulled_by_name="")),
    (f"{ANNULMENTS}_annulled_by_fkey", dict(annulled_by="@nobody")),
])
def test_an_annulment_that_breaks_a_rule_is_refused(bench, constraint, changes):
    with bench.attempt() as connection, bench.refused(constraint):
        bench.annulment(connection, **changes)


def test_a_failed_check_is_annulled_by_a_row_of_its_own(bench):
    """An annulment is an INSERT beside the journal: the row it is about neither changes nor has to."""
    journal = bench.tables[JOURNAL]
    with bench.attempt() as connection:
        was = connection.execute(select(journal).order_by(journal.c.id)).all()
        bench.annulment(connection)
        bench.annulment(connection, check_id="@weekly_failed", kind="control_standard")
        assert connection.execute(select(journal).order_by(journal.c.id)).all() == was


def test_an_annulment_is_never_rewritten_or_deleted(bench):
    rows = bench.tables[ANNULMENTS]
    for statement in (*(rows.update().values({column.name: bench.another(column)}) for column in rows.columns), rows.delete()):
        with bench.attempt() as connection:
            bench.annulment(connection)
            with bench.rewritten(ANNULMENTS):
                connection.execute(statement)


def test_an_annulled_check_stays_in_the_journal_as_the_failed_one_it_was(bench):
    journal = bench.tables[JOURNAL]
    failed = journal.c.id == bench.ids["kit_failed"]
    for statement in (journal.update().where(failed).values(passed=True, kit_ratio=0.5), journal.delete().where(failed)):
        with bench.attempt() as connection:
            bench.annulment(connection)
            with bench.rewritten(JOURNAL):
                connection.execute(statement)


def test_a_control_adapter_is_connected_three_times_and_recorded_to_its_card(bench):
    group = bench.new()
    with bench.attempt() as connection:
        file_id = bench.file(connection, "@adapter")
        for number in (1, 2, 3):
            bench.item(connection, group_id=group, connection_no=number,
                       **(dict(recorded_file_id=file_id, recorded_at=AT) if number == 3 else {}))
    for constraint, changes in (
            ("ck_vna_bench_items_repeat", dict(kind="flex", target="thru", instrument_id=None, connection_no=2)),
            ("ck_vna_bench_items_recorded_file", dict(kind="kit_standards", target="thru", standard="THRU",
                                                      recorded_file_id="@other_file", recorded_at=AT))):
        with bench.attempt() as connection, bench.refused(constraint):   # the other kinds are held as before
            bench.item(connection, **changes)


def test_only_the_rule_about_older_weekly_rows_is_left_unvalidated(bench):
    if not bench.postgresql:
        pytest.skip("NOT VALID exists in PostgreSQL only")
    with bench.engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT c.conname, c.contype, c.convalidated, c.condeferred FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = current_schema() AND t.relname = ANY(:tables)"),
            {"tables": [*NEW, *TOUCHED]}).all()
        predicates = dict(connection.execute(text(
            "SELECT i.relname, pg_get_expr(x.indpred, x.indrelid) FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid "
            "JOIN pg_namespace n ON n.oid = i.relnamespace WHERE n.nspname = current_schema() AND x.indisunique "
            "AND i.relname = ANY(:names)"), {"names": list(IN_FORCE)}).all())
    assert [name for name, _type, validated, _deferred in rows if not validated] == ["ck_vna_check_reference"]
    assert all(deferred for _name, type_, _validated, deferred in rows if type_ == "f")   # keys are checked at COMMIT
    assert predicates == {"uq_vna_control_standards_vna_active": "(retired_at IS NULL)",
                          "uq_vna_control_standards_adapter_active": "(retired_at IS NULL)",
                          "uq_vna_reference_curves_active": "(superseded_at IS NULL)"}


@pytest.mark.parametrize("what", ["appointment", "curve", "repeat", "file", "annulment"])
def test_the_downgrade_refuses_to_lose_records(bench, what):
    with bench.engine.begin() as connection:
        made = []
        if what in ("appointment", "curve"):
            made.append((STANDARDS, bench.standard(connection)))
        if what == "curve":
            bench.ids["standard"] = made[0][1]
            made.insert(0, (CURVES, bench.curve(connection)))
        if what == "repeat":
            made.append((ITEMS, bench.item(connection, connection_no=2)))
        if what == "file":
            made.append((ITEMS, bench.item(connection, recorded_file_id="@other_file", recorded_at=AT)))
        if what == "annulment":
            bench.annulment(connection)
    try:
        with pytest.raises(RuntimeError, match="0274 откат: .* откат их потерял бы"):
            command.downgrade(_config(bench.url), bench.parent)
        assert inspect(bench.engine).has_table(CURVES)
    finally:
        with bench.engine.begin() as connection, bench.records_open(connection):
            for table in (USES, ANNULMENTS):
                connection.execute(bench.tables[table].delete())
            for table, key in made:
                connection.execute(bench.tables[table].delete().where(bench.tables[table].c.id == key))


def test_the_downgrade_restores_the_old_schema_and_rows_exactly(bench):
    with bench.engine.begin() as connection, bench.records_open(connection):   # what the refusals above left behind in the queue of commands
        for table in ("production_vna_artifacts", "production_vna_commands"):
            used = select(bench.tables[ITEMS].c["artifact_id" if table.endswith("artifacts") else "command_id"])
            rows = bench.tables[table]
            connection.execute(rows.delete().where(rows.c.session_id == bench.ids["session"], rows.c.id.not_in(used)))
    after = bench.definitions()
    command.downgrade(_config(bench.url), bench.parent)
    assert evidence(bench.engine) == bench.before["evidence"]
    # Word for word: exactly the triggers and the function of 0274 are gone, those of 0273 are as they were and on.
    assert bench.definitions() == bench.before["definitions"]
    command.upgrade(_config(bench.url), REVISION)
    assert bench.definitions()["triggers"] == after["triggers"]
    bench.reflect()
    assert bench.rows(JOURNAL) == {key: {**row, "reference_id": None} for key, row in bench.before[JOURNAL].items()}


@pytest.fixture()
def fresh(bench, tmp_path, monkeypatch):
    """An unseeded SQLite database before 0274, upgraded as asked."""
    if bench.empty is None:
        pytest.skip("checked on SQLite")
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    shutil.copyfile(bench.empty, path)
    url = f"sqlite+pysqlite:///{path.as_posix()}"
    engine = create_engine(url, poolclass=NullPool)
    yield lambda revision: command.upgrade(_config(url), revision) or engine
    engine.dispose()


def test_every_step_of_the_repository_passes_the_guards(bench):
    """On the tables as the migrations made them, with every trigger there is: the repository closes and adds, nothing else."""
    command.upgrade(_config(bench.url), "head")   # what the model states
    # A later migration may switch a guard off or, on SQLite, rebuild one of these tables and lose its triggers silently.
    assert _own_triggers(bench.postgresql) <= bench.definitions()["triggers"].keys()
    with Session(bench.engine, expire_on_commit=False) as session:
        stand = Stand(session)
        stand.check("kit_standards")
        standard = stand.appoint()
        first = stand.take(standard)
        for use in ("control_only", "shared"):
            stand.appoint(stand_use=use, reason="второй переход", current=(standard.id, standard.version))
        second = stand.take(standard, reason="переход упал")
        stand.appoint(stand.spare, reason="переход упал", current=(standard.id, standard.version))
        assert [use for _version, use, _who, _why in stand.uses(standard)] == ["shared", "control_only", "shared"]
        assert (standard.in_force, first.in_force, second.in_force) == (None, None, None)
        stand.annul(stand.check("kit_standards", passed=False, at=NOW + timedelta(hours=1)))
        assert stand.stops() == []
        if bench.postgresql:
            session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))   # what COMMIT checks
        else:
            assert not session.execute(text("PRAGMA foreign_key_check")).all()
        session.rollback()


def test_the_seeder_fills_a_database_at_0274_for_the_next_migration(fresh):
    """Once 0274 is head-1, CI seeds it generically: the new tables stay empty and their keys make no cycle."""
    inserted = seed(fresh(REVISION))
    assert inserted[SESSIONS] and not {*NEW, JOURNAL} & set(inserted)


def _shape(engine, table: str) -> dict:
    """What the database holds of a table, in an order of its own (a rebuild on SQLite reorders constraints)."""
    look = inspect(engine)
    return dict(
        columns={c["name"]: (str(c["type"]), c["nullable"], c["default"]) for c in look.get_columns(table)},
        checks={c["name"]: c["sqltext"] for c in look.get_check_constraints(table)},
        keys={(tuple(k["constrained_columns"]), k["referred_table"], tuple(k["referred_columns"]), k["name"],
               *(k["options"].get(name) for name in ("ondelete", "deferrable", "initially")))
              for k in look.get_foreign_keys(table)},
        uniques={(u["name"], tuple(u["column_names"])) for u in look.get_unique_constraints(table)},
        indexes={(i["name"], tuple(i["column_names"]), bool(i["unique"]),
                  str((i.get("dialect_options") or {}).get("sqlite_where", ""))) for i in look.get_indexes(table)})


MODEL = NO_WMI + ("from sqlalchemy import create_engine; from app.shared.persistence import create_schema; "
                  "create_schema(create_engine(sys.argv[1]))")


def test_the_model_states_what_the_migrations_made(fresh, tmp_path):
    """The tests and the preview are built from the model, production from the migrations: one set of rules. The model is
    built in a process of its own: once a PostgreSQL test has added a key by ALTER, SQLAlchemy leaves that key out of every
    later CREATE TABLE of its process (`AddConstraint`), and the answer would depend on the order of the tests."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'model.db').as_posix()}"
    subprocess.run([sys.executable, "-c", MODEL, url], cwd=Path(__file__).parents[2], check=True, timeout=120)
    migrated, model = fresh("head"), create_engine(url, poolclass=NullPool)
    for table in (*NEW, *TOUCHED):
        assert _shape(model, table) == _shape(migrated, table), table
