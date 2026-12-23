"""0271: выданные документы хранят стенные часы, с которыми выданы. Старая строка получает часы прежнего пояса (на
PostgreSQL — пересчётом момента, в SQLite они и записаны), паспорта после этого снова неизменны, откат снимает только колонки.

Быстрые тесты идут на копиях шести таблиц и четырёх, из которых берётся решение ОТК (без внешних ключей): SQLite — всегда,
PostgreSQL — только loopback erp_stock_test (CI job migrations-pg). Настоящая цепочка миграций — на SQLite с засеянной базой."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
import hashlib
import importlib.util
import logging
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import CheckConstraint, Column, MetaData, Table, create_engine, inspect, select, text, update
from sqlalchemy import types as sqltypes
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

import app.database  # noqa: F401 — все таблицы в метаданных
from app.modules.production.instrument_characterization import measurement_stamps
from app.main import app as erp
from app.modules.production.infrastructure import ProductionQcReviewRow
from app.modules.production.passport_documents import ProductionBatchPassportDocumentRow
from app.shared.clock import SHOP_TZ, shop_now, shop_wall
from app.shared.persistence import Base
from tests.migrations.seed_any_revision import seed
from tests.production import test_api as shop_api
from tests.production.test_api import production_api  # noqa: F401

VERSIONS = Path(__file__).parents[2] / "migrations" / "versions"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(name, next(VERSIONS.glob(f"{name}_*.py")))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MIGRATION = _module("0271")
OLD = timezone(timedelta(hours=3))          # прежний пояс сервера, без летнего времени
TARGETS = (MIGRATION.REVISIONS, MIGRATION.CARDS, MIGRATION.ISSUES, MIGRATION.FILES, MIGRATION.PASSPORTS, MIGRATION.BATCHES)
SOURCES = ("production_vswr_measurements", "production_qc_reviews", "production_qc_inspections", "production_serials")
NEW = {MIGRATION.REVISIONS: {"issued_local"}, MIGRATION.CARDS: {"issued_local"}, MIGRATION.ISSUES: {"approved_local"},
       MIGRATION.FILES: {"measured_local", "calibrated_local"}, MIGRATION.PASSPORTS: {"issued_local", "decided_local"},
       MIGRATION.BATCHES: {"issued_local", "decided_local"}}


def at(*parts: int) -> datetime:
    """Момент по часам прежнего пояса: в PostgreSQL — момент, в SQLite — те же стенные часы без пояса."""
    return datetime(*parts, tzinfo=OLD)


def wall(*parts: int) -> datetime:
    return datetime(*parts)


NIGHT, DAY, AUTUMN = (2026, 12, 1, 0, 30), (2026, 12, 2, 14, 5, 7), (2026, 10, 20, 0, 15)   # 23:15 накануне по Берлину


def _bare(name: str, metadata: MetaData) -> Table:
    """Таблица модели без внешних ключей; у шести таблиц миграции — с их CHECK, у источников — без."""
    model = Base.metadata.tables[name]
    checks = [CheckConstraint(str(item.sqltext), name=item.name) for item in model.constraints
              if isinstance(item, CheckConstraint) and item.name and name in TARGETS]
    return Table(name, metadata, *(Column(c.name, c.type, primary_key=c.primary_key, nullable=c.nullable,
                                          server_default=c.server_default.arg if c.server_default is not None else None)
                                   for c in model.columns), *checks)


@contextmanager
def _postgres_schema():
    """(адрес, имя временной схемы) на loopback erp_stock_test; без адреса — пропуск. Схема удаляется после теста."""
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (0271 not verified on PostgreSQL)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url, schema = url.set(drivername="postgresql+psycopg"), f"erp_stamps_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    try:
        yield url, schema
    finally:
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


@pytest.fixture(params=["sqlite", "postgresql"])
def engine(request, tmp_path):
    if request.param == "sqlite":
        engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'old.db').as_posix()}", poolclass=NullPool)
        yield engine
        engine.dispose()
        return
    with _postgres_schema() as (url, schema):
        # Пояс сессии нарочно не тот и не другой: пересчёт не должен от него зависеть.
        engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema} -ctimezone=Asia/Tokyo"})
        yield engine
        engine.dispose()


def _run(engine, action) -> None:
    with engine.begin() as connection, Operations.context(MigrationContext.configure(connection)):
        action()


def _filler(column: Column):
    kind = column.type
    if isinstance(kind, sqltypes.Uuid):
        return uuid4()
    if isinstance(kind, sqltypes.Boolean):
        return False
    if isinstance(kind, sqltypes.JSON):
        return {}
    if isinstance(kind, sqltypes.DateTime):
        return at(2026, 11, 1, 12)
    if isinstance(kind, (sqltypes.Integer, sqltypes.Numeric)):
        return 1
    return b"x" if isinstance(kind, sqltypes.LargeBinary) else "x"


class Rows:
    def __init__(self, engine):
        self.engine, self.tables = engine, MetaData()
        self.tables.reflect(bind=engine)

    def add(self, table: str, **values) -> UUID:
        target = Base.metadata.tables[table]
        row = {c.name: _filler(c) for c in target.columns
               if not c.nullable and c.server_default is None and c.name in self.tables.tables[table].c}
        row.update({"id": uuid4()} if "id" in row else {}, **values)
        typed = Table(table, MetaData(), *(Column(name, target.c[name].type) for name in row))
        with self.engine.begin() as connection:
            connection.execute(typed.insert(), [row])
        return row["id"]


@pytest.fixture
def old(engine):
    """Схема 0268 с действующими триггерами паспортов: модель сегодняшняя, колонки 0271 сняты её же откатом."""
    metadata = MetaData()
    for name in (*TARGETS, *SOURCES):
        _bare(name, metadata)
    metadata.create_all(engine)
    with engine.begin() as connection:
        for number in ("0226", "0236"):
            made = _module(number)
            if engine.dialect.name == "postgresql":
                connection.exec_driver_sql(f"CREATE FUNCTION {made.FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$ "
                                           f"BEGIN RAISE EXCEPTION '{made.MESSAGE}'; END $$")
                connection.exec_driver_sql(f"CREATE TRIGGER {made.TRIGGER} BEFORE UPDATE ON {made.TABLE} "
                                           f"FOR EACH ROW EXECUTE FUNCTION {made.FUNCTION}()")
            else:
                connection.exec_driver_sql(f"CREATE TRIGGER {made.TRIGGER} BEFORE UPDATE ON {made.TABLE} "
                                           f"BEGIN SELECT RAISE(ABORT, '{made.MESSAGE}'); END")
    _run(engine, MIGRATION.downgrade)
    for name, columns in NEW.items():
        assert not columns & {column["name"] for column in inspect(engine).get_columns(name)}
    return Rows(engine)


def _stamps(engine, table: str) -> dict:
    model = Base.metadata.tables[table]
    typed = Table(table, MetaData(), Column("id", model.c.id.type), *(Column(name, model.c[name].type) for name in sorted(NEW[table])))
    with engine.connect() as connection:
        return {row[0]: row[1] if len(row) == 2 else tuple(row[1:]) for row in connection.execute(typed.select())}


def _contents(engine, table: str) -> list:
    keep = [column["name"] for column in inspect(engine).get_columns(table) if column["name"] not in NEW[table]]
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT {', '.join(keep)} FROM {table} ORDER BY id")).all()


def _passport(rows: Rows, issued: datetime, basis: str, **values) -> UUID:
    pdf = f"%PDF {basis} {issued}".encode()
    return rows.add(MIGRATION.PASSPORTS, basis_key=basis, factory_number="FRX.999К.1.КБ1.1", file_name="Паспорт.pdf", pdf=pdf,
                    sha256=hashlib.sha256(pdf).hexdigest(), issued_at=issued, issued_by="Контролёр", measurement_id=None, **values)


def _batch(rows: Rows, issued: datetime, **values) -> UUID:
    return rows.add(MIGRATION.BATCHES, **{
        "number": "ПС.999К.1.КБ1.П1", "basis_key": "batch:abc", "quantity": 3, "first_factory_number": "FRX.999К.1.КБ1.1",
        "last_factory_number": "FRX.999К.1.КБ1.3", "file_name": "Паспорт.pdf", "pdf": b"%PDF", "sha256": "a" * 64,
        "issued_at": issued, "issued_by": "Контролёр", **values})


def test_every_old_document_keeps_the_wall_clock_it_was_issued_with(old, engine):
    revisions = {old.add(MIGRATION.REVISIONS, revision=number, occurred_at=at(*moment), source="manual"): wall(*moment)
                 for number, moment in enumerate((NIGHT, DAY, AUTUMN), 1)}
    cards = {old.add(MIGRATION.CARDS, item_index=f"КБ{number}", issued_at=at(*moment) if moment else None):
             wall(*moment) if moment else None for number, moment in enumerate((NIGHT, DAY, None), 1)}
    issues = {old.add(MIGRATION.ISSUES, change_no=0, sequence_no=number, status="active", litera="", method_code="85", site="",
                      approved_at=at(*moment) if moment else None): wall(*moment) if moment else None
              for number, moment in enumerate((NIGHT, AUTUMN, None), 1)}

    def file(name, header="", uploaded=NIGHT):
        return old.add(MIGRATION.FILES, kind="Прочее", file_name=name, content=(header + "# HZ S RI R 50\n1 0 0\n").encode(),
                       uploaded_at=at(*uploaded))
    files = {
        # Файл стенда: снят и откалиброван ночью — дата замера, номер паспорта и время калибровки остаются прежними.
        file("Замер ВАЦ 1.s2p", "! captured=2026-12-01T00:30:00+03:00; calibration=2026-11-30T21:10:00+00:00\n", DAY):
            (wall(2026, 12, 1, 0, 10), wall(2026, 12, 1, 0, 30)),
        file("Замер ВАЦ 2.s2p", "! captured=2026-11-18T09:12:00\n! Cal at 2026-11-18T08:08:00\n"):
            (wall(2026, 11, 18, 8, 8), wall(2026, 11, 18, 9, 12)),
        file("Замер ВАЦ 3.s2p", "! Date: 17.11.2026\n"): (None, wall(2026, 11, 17)),
        file("Замер ВАЦ 16.11.2026.S2P"): (None, wall(2026, 11, 16)),
        file("trace.s2p"): (None, wall(*NIGHT)),
        file("Паспорт прибора.pdf"): (None, None),
    }

    serial, other = uuid4(), uuid4()
    measurement = old.add("production_vswr_measurements", serial_id=serial, attempt=1, measured_at=at(2026, 12, 1, 0, 20))
    old.add("production_vswr_measurements", serial_id=serial, attempt=2, measured_at=at(2026, 12, 9, 9))      # позже выдачи
    review = old.add("production_qc_reviews", serial_id=other, attempt=1, decided_at=at(2026, 12, 1, 1, 45))
    conceded = old.add("production_qc_reviews", serial_id=serial, attempt=1, decided_at=at(2026, 12, 1, 3))
    box = uuid4()
    old.add("production_qc_inspections", box_id=box, inspected_at=at(2026, 12, 2, 0, 5))
    issued = (2026, 12, 2, 15, 0)
    passports = {}
    for moment, decided, basis, values in (
            (issued, (2026, 12, 1, 0, 20), str(measurement), {"serial_id": serial, "measurement_id": measurement}),
            ((2026, 12, 9, 0, 40), (2026, 12, 1, 0, 20), f"{measurement}#r2", {"serial_id": serial, "measurement_id": measurement}),
            (issued, (2026, 12, 1, 1, 45), f"review:{review}", {"serial_id": other}),
            (issued, (2026, 12, 1, 0, 20), f"review:{conceded}", {"serial_id": serial}),        # лист сборки печатает замер
            (issued, (2026, 12, 2, 0, 5), f"box:{box}#r2", {"serial_id": uuid4()}),
            (NIGHT, NIGHT, "sample:0123", {"serial_id": uuid4()}),                               # выборка — день выдачи
            (NIGHT, NIGHT, f"review:{uuid4()}", {"serial_id": uuid4()})):
        measured = values.pop("measurement_id", None)
        row = _passport(old, at(*moment), basis, version=len(passports) + 1, **values) if measured is None else old.add(
            MIGRATION.PASSPORTS, basis_key=basis, measurement_id=measured, version=len(passports) + 1, factory_number="FRX.999К.1.КБ1.1",
            file_name="Паспорт.pdf", pdf=b"%PDF", sha256="b" * 64, issued_at=at(*moment), issued_by="Контролёр", **values)
        passports[row] = (wall(*decided), wall(*moment))
    task = uuid4()
    _judged(old, task, 1, decided_at=at(*NIGHT))
    batches = {_batch(old, at(*issued), task_id=task, version=1): (wall(*NIGHT), wall(*issued)),
               _batch(old, at(*AUTUMN), task_id=uuid4(), version=1): (wall(*AUTUMN), wall(*AUTUMN))}

    before = {table: _contents(engine, table) for table in TARGETS}
    _run(engine, MIGRATION.upgrade)

    expected = {MIGRATION.REVISIONS: revisions, MIGRATION.CARDS: cards, MIGRATION.ISSUES: issues, MIGRATION.FILES: files,
                MIGRATION.PASSPORTS: passports, MIGRATION.BATCHES: batches}
    for table, stamps in expected.items():
        assert _stamps(engine, table) == stamps, table
        assert _contents(engine, table) == before[table], table      # моменты, PDF и всё прочее — как были

    # Туда и обратно: откат снимает только новые колонки и оставляет запрет правки, повторный подъём даёт то же.
    _run(engine, MIGRATION.downgrade)
    for table, columns in NEW.items():
        assert not columns & {column["name"] for column in inspect(engine).get_columns(table)}
        assert _contents(engine, table) == before[table]
    _refuses_updates(engine)
    _run(engine, MIGRATION.upgrade)
    assert {table: _stamps(engine, table) for table in TARGETS} == expected
    _refuses_updates(engine)


def _judged(rows: Rows, task: UUID, number: int, *attempts: dict, **attempt) -> UUID:
    """Изделие задания с номером FRX.999К.1.КБ1.<number> и его попытки ОТК по порядку (по умолчанию — «Годен»)."""
    serial = rows.add("production_serials", task_id=task, position=number, factory_number=f"FRX.999К.1.КБ1.{number}")
    for index, values in enumerate(attempts or (attempt,), 1):
        rows.add("production_qc_reviews", **{"serial_id": serial, "attempt": index, "state": "accepted", "reason": "",
                                             "disposition": None, "opened_at": at(2026, 11, 20, 9), **values})
    return serial


def test_a_batch_passport_keeps_the_last_decision_among_the_items_it_carries(old, engine, caplog):
    """Правило листа (`batch_passport_data`): считаются только изделия, вошедшие в паспорт, — отбраковка и доработка,
    решённые позже последнего «Годен», на листе не стоят."""
    def day(number, hour=10):
        return at(2026, 12, number, hour)
    issued = {}

    def batch(task, quantity, decided, **values):
        issued[_batch(old, day(10), task_id=task, version=1, quantity=quantity, **values)] = (wall(2026, 12, *decided), wall(2026, 12, 10, 10))

    # Две годны; третье забраковано, четвёртое на доработке, у пятого после «Годен» открыта новая попытка, у шестого она
    # решена уже после выдачи — всё это позже их и в паспорт не вошло.
    task = uuid4()
    _judged(old, task, 1, decided_at=day(1))
    _judged(old, task, 2, {"state": "rework", "decided_at": day(1, 8)}, {"decided_at": day(2)})
    _judged(old, task, 3, state="rejected", disposition="Списание", decided_at=day(5))
    _judged(old, task, 4, state="rework", decided_at=day(6))
    _judged(old, task, 5, {"decided_at": day(7)}, {"state": "open", "decided_at": None, "opened_at": day(8)})
    _judged(old, task, 6, {"decided_at": day(7)}, {"decided_at": day(12), "opened_at": day(8)})
    batch(task, 2, (2, 10), last_factory_number="FRX.999К.1.КБ1.9")

    # «Использовать как есть» до выдачи — в партии; решённое после выдачи и номер вне паспорта — нет.
    task = uuid4()
    _judged(old, task, 1, decided_at=day(1))
    _judged(old, task, 2, state="rejected", disposition="Использовать как есть", decided_at=day(3), disposed_at=day(4))
    _judged(old, task, 3, {"decided_at": day(2)}, {"decided_at": day(12), "opened_at": day(11)})
    _judged(old, task, 7, decided_at=day(9))
    batch(task, 3, (3, 10))

    # «Контроль ОТК» каждое изделие: в паспорте только принятые «партией ОТК» (2 шт.), принятое по одному — своё.
    task = uuid4()
    for number, decided in ((1, 1), (2, 2)):
        _judged(old, task, number, decided_at=day(decided), reason="Принято партией ОТК, отсеяно 1 из 3")
    _judged(old, task, 3, decided_at=day(8))
    batch(task, 2, (2, 10))

    # Брак 05.12 допустили «как есть» уже после выдачи (12.12): в паспорте от 10.12 изделия нет, его решения — тоже.
    task = uuid4()
    for number in (1, 2):
        _judged(old, task, number, decided_at=day(2))
    _judged(old, task, 3, state="rejected", disposition="Использовать как есть", decided_at=day(5), disposed_at=day(12))
    batch(task, 2, (2, 10))

    # Принято, но свой замер КСВН негоден, ждёт контролёра или остался до доработки — изделия в паспорте нет.
    task = uuid4()
    _judged(old, task, 1, decided_at=day(2))
    failed, held, stale = (_judged(old, task, number, *attempts) for number, attempts in (
        (2, [{"decided_at": day(6)}]), (3, [{"decided_at": day(7)}]),
        (4, [{"state": "rework", "decided_at": day(3)}, {"opened_at": day(5), "decided_at": day(8)}])))
    for serial, verdict, meta in ((failed, "fail", {}), (held, "pass", {"confirmation_required": True}), (stale, "pass", {})):
        old.add("production_vswr_measurements", serial_id=serial, attempt=1, measured_at=day(1), verdict=verdict,
                loss_verdict="undefined", verdict_manual=False, file_meta=meta)
    batch(task, 1, (2, 10), last_factory_number="FRX.999К.1.КБ1.9")

    # Приняты коробкой, попыток ОТК нет — день выдачи.
    task = uuid4()
    old.add("production_serials", task_id=task, position=1, factory_number="FRX.999К.1.КБ1.1", status="Принято ОТК")
    batch(task, 1, (10, 10))

    with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
        _run(engine, MIGRATION.upgrade)
    assert caplog.messages == []                      # правило листа объяснило каждый паспорт
    assert _stamps(engine, MIGRATION.BATCHES) == issued
    with pytest.raises(DBAPIError, match="Выданный паспорт на партию не меняется"), engine.begin() as connection:
        connection.execute(text(f"UPDATE {MIGRATION.BATCHES} SET issued_by = 'другой'"))


def test_a_batch_passport_the_rule_does_not_explain_is_counted_in_the_log(old, engine, caplog):
    """В паспорте одно изделие, а годных по журналу два (КСВН второго требовала ЭТК — в базе этого не видно): берётся
    последнее решение, но миграция говорит, сколько таких паспортов; содержимого строк в журнале нет."""
    task, fine = uuid4(), uuid4()
    _judged(old, task, 1, decided_at=at(2026, 12, 1, 10))
    _judged(old, task, 2, decided_at=at(2026, 12, 3, 10))
    _judged(old, fine, 1, decided_at=at(2026, 12, 2, 10))
    unexplained = _batch(old, at(2026, 12, 10, 10), task_id=task, version=1, quantity=1)
    explained = _batch(old, at(2026, 12, 10, 10), task_id=fine, version=1, quantity=1)
    with caplog.at_level(logging.WARNING, logger="alembic.runtime.migration"):
        _run(engine, MIGRATION.upgrade)
    [message] = caplog.messages
    assert "паспортов на партию 2, из них решение ОТК не объясняется правилом листа — 1" in message
    assert "FRX" not in message and str(unexplained) not in message
    stamps = _stamps(engine, MIGRATION.BATCHES)
    assert (stamps[unexplained][0], stamps[explained][0]) == (wall(2026, 12, 3, 10), wall(2026, 12, 2, 10))


# --- миграция и лист дают одно решение: приложение на пустой базе ---------------------------------------------------------


@pytest.fixture(params=["sqlite", "postgresql"])
def shop(request, monkeypatch):
    """`production_api` (клиент приложения) на SQLite в памяти или во временной схеме PostgreSQL. Штамп считается в поясе
    цеха: документы теста выдаёт сегодняшнее приложение."""
    monkeypatch.setattr(MIGRATION, "OLD_ZONE", SHOP_TZ.key)
    if request.param == "sqlite":
        yield request.getfixturevalue("production_api")[0]
        return
    with _postgres_schema() as (url, schema):
        # Внешние ключи тестовые данные не соблюдают (в SQLite они выключены) — на PostgreSQL их проверка выключена так же.
        options = f"-csearch_path={schema} -ctimezone={SHOP_TZ.key} -csession_replication_role=replica"
        engines = []

        def connect(*_args, **_kwargs):
            engines.append(create_engine(url, connect_args={"options": options}))
            return engines[-1]
        monkeypatch.setattr(shop_api, "create_engine", connect)
        try:
            yield request.getfixturevalue("production_api")[0]
        finally:
            for engine in engines:
                engine.dispose()


def _clock(*parts: int) -> None:
    """Часы сервера; подмену снимает `production_api` в конце теста."""
    erp.dependency_overrides[shop_now] = lambda: datetime(*parts, tzinfo=SHOP_TZ)


def _decide_later(serial_id: str, *parts: int) -> None:
    with erp.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionQcReviewRow).where(ProductionQcReviewRow.serial_id == UUID(serial_id))
                            .values(decided_at=datetime(*parts, tzinfo=SHOP_TZ)))
        uow.commit()


def _restored() -> list[datetime]:
    """Решения паспортов на партию, как их записала бы миграция: колонка сначала испорчена."""
    with erp.state.production_uow_factory() as uow:
        uow.session.execute(update(ProductionBatchPassportDocumentRow).values(decided_local=datetime(2000, 1, 1)))
        with Operations.context(MigrationContext.configure(uow.session.connection())):
            MIGRATION._stamp_batches()
        found = list(uow.session.scalars(select(ProductionBatchPassportDocumentRow.decided_local)))
        uow.session.rollback()
    return found


def _issued_sheet(client, task: dict) -> dict:
    base = f"/api/production/qc/tasks/{task['id']}/batch-passport"
    assert client.get(base + ".pdf").status_code == 200
    return client.get(base).json()


def test_the_migration_and_the_sheet_name_one_decision_for_items_accepted_as_a_batch(shop):
    """«Контроль ОТК» каждое изделие: принятое по одному, отбраковка и доработка решены позже партии — на листе их нет."""
    from tests.production.test_qc_items import QUALITY, _caliper, _decide, _hand
    from tests.workflows.test_coax_vswr_api import _as, _launch
    from tests.workflows.test_item_passport import _multimeter, _pass_checks
    from tests.workflows.test_otk_sample import _harness
    from tests.workflows.test_qc_batch_accept import _post, _sift, _window

    _clock(2026, 12, 1, 9)
    _as(QUALITY)
    task = _launch(shop, _harness({"mode": "all"}), key="batch-decision", quantity=6)
    _hand(task, 6)
    first = _window(shop, task)["items"][0]
    tools = (_caliper(shop), _multimeter(shop))
    single = _decide(shop, first["serial_id"], _pass_checks(shop, first["serial_id"], *tools, first["number"]), "accept")
    assert single.status_code == 200, single.text
    _clock(2026, 12, 1, 10, 15)
    window = _window(shop, task)
    second, third, *_rest = window["items"]
    accepted = _post(shop, task, window["task"]["version"], [
        _sift(second, "rework", {"code": "4.13.1", "location": "Х1"}), _sift(third, "reject", {"code": "4.1.1", "location": "Х2"}),
    ], items=[item["serial_id"] for item in window["items"]])
    assert accepted.status_code == 200 and accepted.json()["accepted"] == 3, accepted.text
    for item, minute in ((first, 45), (second, 50), (third, 55)):
        _decide_later(item["serial_id"], 2026, 12, 1, 11, minute)
    _clock(2026, 12, 1, 12, 30)
    sheet = _issued_sheet(shop, task)
    assert sheet["quantity"] == 3
    assert _restored() == [shop_wall(datetime.fromisoformat(sheet["inspected_at"]))] == [datetime(2026, 12, 1, 10, 15)]


def test_the_migration_and_the_sheet_name_one_decision_when_a_reject_is_conceded_after_the_issue(shop):
    """Изделия 1, 2, 4 годны 02.12, изделие 3 забраковано 05.12, паспорт выдан 10.12, «как есть» решили 12.12: на листе —
    02.12, хотя сегодня изделие 3 считается допущенным."""
    from tests.production.test_qc_items import QUALITY, _caliper, _card, _decide, _hand
    from tests.workflows.test_coax_vswr_api import _as, _launch
    from tests.workflows.test_item_passport import _minor_defect, _multimeter, _pass_checks
    from tests.workflows.test_otk_sample import _accept, _dispose, _harness, _item, _task_card

    _clock(2026, 12, 2, 9)
    _as(QUALITY)
    task = _launch(shop, _harness({"mode": "sample", "every": 2}, index="КБ15"), key="batch-conceded", quantity=4)
    _hand(task, 4)
    tools = (_caliper(shop), _multimeter(shop))
    _accept(shop, _item(_task_card(shop, task), 1), tools)           # образец 1 — с ним принято и изделие 2
    rejected = _item(_task_card(shop, task), 3)
    version = _pass_checks(shop, rejected["serial_id"], *tools, rejected["factory_number"])
    visual = next(check for check in _card(shop, rejected["serial_id"])["checks"] if check["kind"] == "visual")
    failed = shop.post(f"/api/production/qc/items/{rejected['serial_id']}/checks/{visual['position']}",
                       json={"version": version, "result": "fail"})
    assert _decide(shop, rejected["serial_id"], failed.json()["version"], "reject", defect_character="4.1 Внешний вид",
                   defect_description="Царапина изоляции").status_code == 200
    _minor_defect(rejected["serial_id"])
    _clock(2026, 12, 2, 10, 30)
    _accept(shop, _item(_task_card(shop, task), 4), tools)           # после брака образца — каждое изделие
    _decide_later(rejected["serial_id"], 2026, 12, 5, 9)
    _clock(2026, 12, 10, 12)
    sheet = _issued_sheet(shop, task)
    assert sheet["quantity"] == 3 and sheet["numbers"]["first"].endswith(".1") and sheet["numbers"]["last"].endswith(".4")
    printed = shop_wall(datetime.fromisoformat(sheet["inspected_at"]))
    _clock(2026, 12, 12, 9)
    assert _dispose(shop, rejected["serial_id"], "Акт 12.12-1").status_code == 200
    assert _restored() == [printed] == [datetime(2026, 12, 2, 10, 30)]


def _refuses_updates(engine) -> None:
    for table, message in ((MIGRATION.PASSPORTS, "Выданный паспорт качества не меняется"),
                           (MIGRATION.BATCHES, "Выданный паспорт на партию не меняется")):
        with pytest.raises(DBAPIError, match=message), engine.begin() as connection:
            connection.execute(text(f"UPDATE {table} SET issued_by = 'другой'"))


def test_an_issued_row_without_a_stamp_is_refused(old, engine):
    _run(engine, MIGRATION.upgrade)
    rows = Rows(engine)
    card = dict(item_index="КБ1", issued_at=at(*DAY))
    issue = dict(change_no=0, sequence_no=1, status="active", litera="", method_code="85", site="", approved_at=at(*DAY))
    file = dict(kind="Прочее", file_name="Замер.S2P", content=b"x", uploaded_at=at(*DAY))
    refused = [
        (MIGRATION.REVISIONS, dict(revision=1, occurred_at=at(*DAY), source="manual", issued_local=None), "issued_local"),
        (MIGRATION.CARDS, {**card, "issued_local": None}, "ck_techcard_projects_issued_local"),
        (MIGRATION.CARDS, {**card, "issued_at": None, "issued_local": wall(*DAY)}, "ck_techcard_projects_issued_local"),
        (MIGRATION.ISSUES, {**issue, "approved_local": None}, "ck_td_issues_approved_local"),
        (MIGRATION.FILES, {**file, "measured_local": None}, "ck_production_instrument_files_measured_local"),
    ]
    for table, values, name in refused:
        with pytest.raises(IntegrityError, match=name):
            rows.add(table, **values)
    for column in ("issued_local", "decided_local"):
        with pytest.raises(IntegrityError, match=column):
            _passport(rows, at(*DAY), "sample:1", version=1, **{"issued_local": wall(*DAY), "decided_local": wall(*DAY), column: None})
    rows.add(MIGRATION.CARDS, **{**card, "issued_local": wall(*DAY)})
    rows.add(MIGRATION.ISSUES, **{**issue, "approved_local": wall(*DAY)})
    rows.add(MIGRATION.FILES, **{**file, "measured_local": wall(*DAY)})


@pytest.mark.parametrize("table", [MIGRATION.PASSPORTS, MIGRATION.BATCHES])
def test_without_the_immutability_trigger_nothing_is_migrated(old, engine, table):
    _passport(old, at(*NIGHT), "sample:1", version=1, serial_id=uuid4())
    _run(engine, lambda: MIGRATION._drop_trigger(table))
    with pytest.raises(RuntimeError, match=f"у {table} нет действующего триггера"):
        _run(engine, MIGRATION.upgrade)
    if engine.dialect.name == "postgresql":      # одна транзакция: отказ не оставляет ни колонок, ни снятых триггеров
        assert "issued_local" not in {column["name"] for column in inspect(engine).get_columns(MIGRATION.REVISIONS)}
        assert "issued_local" not in {column["name"] for column in inspect(engine).get_columns(MIGRATION.PASSPORTS)}


def test_a_trigger_that_comes_back_different_is_refused(old, engine, monkeypatch):
    real, seen = MIGRATION._trigger, []

    def altered(table: str) -> str:
        seen.append(table)
        return real(table) + (" -- другой" if seen.count(table) > 1 else "")
    monkeypatch.setattr(MIGRATION, "_trigger", altered)
    with pytest.raises(RuntimeError, match=f"триггер {MIGRATION.TRIGGERS[MIGRATION.PASSPORTS]} вернулся другим"):
        _run(engine, MIGRATION.upgrade)


def test_the_migration_reads_a_file_header_exactly_as_the_app_does(monkeypatch):
    """Замороженная копия разбора и код приложения дают один штамп (при одном и том же поясе)."""
    monkeypatch.setattr(MIGRATION, "OLD_ZONE", SHOP_TZ.key)
    uploaded = datetime(2026, 12, 1, 23, 30, tzinfo=UTC)
    headers = ("", "! captured=2026-12-01T00:30:00+03:00\n", "! x; captured=2026-12-01T00:30:00 y\n", "! CAPTURED=2026-12-01T00:30Z\n",
               "! captured=2026-12-01Tночью\n", "! captured=2026-13-45T00:30:00\n! Date 02.12.26\n", "! Date: 2026.12.03\n",
               "! calibration=2026-12-01T00:30:00.5+03:00\n", "! Cal ACM at 2026-12-01T08:08:00Z\n! calibration=2026-12-02T01:00\n",
               "!" + "x" * 2100 + " at 2026-12-01T08:08:00Z\n", "! нет\n" * 120 + "! calibration=2026-12-01T08:08:00\n",
               "! calibration=2026-99-01T08:08:00\n! calibration=2026-12-04T08:08:00\n")
    for header in headers:
        for encoding in ("utf-8", "utf-8-sig", "cp1251", "utf-16"):
            content = (header + "# HZ S RI R 50\n").encode(encoding)
            for name in ("Замер ВАЦ 1.s2p", "Замер ВАЦ 05.12.2026.S2P"):
                local = uploaded.astimezone(SHOP_TZ).replace(tzinfo=None)
                assert MIGRATION._file_stamps(name, content, local) == measurement_stamps(name, content, uploaded), (header, encoding)
    assert measurement_stamps("Паспорт.pdf", b"! captured=2026-12-01T00:30:00\n", uploaded) == (None, None)


# --- настоящая цепочка миграций на SQLite -----------------------------------------------------------------------------


def _config(path: Path) -> Config:
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


def test_the_chain_on_seeded_data_keeps_the_schema_around_the_new_columns(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), MIGRATION.down_revision)
    engine = create_engine(f"sqlite+pysqlite:///{path.as_posix()}", poolclass=NullPool)
    seed(engine)

    def shape() -> dict:
        found = inspect(engine)
        return {table: (sorted(item["name"] for item in found.get_check_constraints(table)),
                        sorted(str(item["constrained_columns"]) for item in found.get_foreign_keys(table)),
                        sorted(item["name"] or "" for item in found.get_unique_constraints(table)),
                        [column["name"] for column in found.get_columns(table)]) for table in TARGETS}

    def objects() -> list:
        with sqlite3.connect(path) as connection:
            return connection.execute(
                "SELECT type, name, sql FROM sqlite_master WHERE type IN ('trigger', 'index') ORDER BY 1, 2").fetchall()
    before, indexes = shape(), objects()
    counts = {table: len(_contents(engine, table)) for table in TARGETS}
    assert min(counts.values()) > 0

    command.upgrade(_config(path), MIGRATION.revision)
    after = shape()
    for table in TARGETS:
        added = {MIGRATION.CHECKS[table][0]} if table in MIGRATION.CHECKS else set()
        assert set(after[table][0]) - set(before[table][0]) == added and set(before[table][0]) <= set(after[table][0])
        assert after[table][1:3] == before[table][1:3] and set(after[table][3]) - set(before[table][3]) == NEW[table]
        assert len(_contents(engine, table)) == counts[table]
    assert objects() == indexes
    command.downgrade(_config(path), MIGRATION.down_revision)
    assert shape() == before and objects() == indexes
    command.upgrade(_config(path), MIGRATION.revision)
    engine.dispose()
