"""Migration 0269 (plan «ОТК: возврат доработки по коробке», T1): the journal of items rejected by a box inspection.

Synthetic rows on a database seeded at 0268 (SQLite here; the same scenario on PostgreSQL, opt-in): the backfill writes
journal rows only — every «Брак» item in the box of an inspection with `rejected > 0`, closed `scrapped` under a
«Списание» decision, open otherwise — and changes no serial, box, inspection or decision; a reject count without its
items, a decision with an unknown word or a «Списание» without its author are refused before anything is written; the
reconciliation is printed; the downgrade refuses to lose what the backfill can't rebuild."""

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from tests.migrations.seed_any_revision import seed

AFTER = "0269_qc_rejected_pieces"
BEFORE = "0268_request_checks"
DECIDED = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
SNAPSHOT_TABLES = ("production_serials", "production_boxes", "production_qc_inspections", "production_qc_decisions",
                   "production_tasks")


def _config(url: str) -> Config:
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def _id(engine, value):
    """A UUID as the dialect stores it through `text()`: SQLite CHAR(32) hex, PostgreSQL uuid."""
    value = value if isinstance(value, UUID) else UUID(str(value))
    return value.hex if engine.dialect.name == "sqlite" else value


class Scenario:
    """Inspections I1 (2 rejects, undecided), I2 (1, «Списание»), I3 (1, «Доработка»); S5 accepted in I1's box, S6
    «Брак» in the box of I4 that has no reject (not journaled, printed as such), the rest in work."""

    def __init__(self, engine):
        self.engine = engine
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM production_qc_decisions"))
            inspections = connection.execute(text("SELECT id, box_id FROM production_qc_inspections ORDER BY id")).all()
            serials = list(connection.execute(text("SELECT id FROM production_serials ORDER BY id")).scalars())
            assert len(inspections) >= 4 and len(serials) >= 6, (len(inspections), len(serials))
            connection.execute(text("UPDATE production_serials SET status = 'В работе', current_box_id = NULL"))
            connection.execute(text("UPDATE production_qc_inspections SET rejected = 0"))
            # Inspected boxes are confirmed (the seeder writes a placeholder word the app's readers can't map).
            connection.execute(text("UPDATE production_boxes SET status = 'Подтверждена'"))
            (self.i1, b1), (self.i2, b2), (self.i3, b3), (_i4, b4) = inspections[:4]
            self.s = serials[:6]
            for serial, box, status in ((0, b1, "Брак"), (1, b1, "Брак"), (2, b2, "Брак"), (3, b3, "Брак"),
                                        (4, b1, "Принято ОТК"), (5, b4, "Брак")):
                connection.execute(text("UPDATE production_serials SET status = :status, current_box_id = :box "
                                        "WHERE id = :id"), {"status": status, "box": box, "id": self.s[serial]})
            for inspection, rejected in ((self.i1, 2), (self.i2, 1), (self.i3, 1)):
                connection.execute(text("UPDATE production_qc_inspections SET rejected = :n WHERE id = :id"),
                                   {"n": rejected, "id": inspection})
            for inspection, disposition in ((self.i2, "Списание"), (self.i3, "Доработка")):
                self.decide(connection, inspection, disposition)

    def decide(self, connection, inspection, disposition, by="Мастер"):
        connection.execute(text(
            "INSERT INTO production_qc_decisions (id, inspection_id, disposition, decided_by, decided_at, act_reference) "
            "VALUES (:id, :inspection, :disposition, :by, :at, 'Акт 1')"),
            {"id": _id(self.engine, uuid4()), "inspection": inspection, "disposition": disposition, "by": by,
             "at": DECIDED})

    def snapshot(self) -> dict[str, list]:
        with self.engine.connect() as connection:
            return {table: [tuple(row) for row in connection.execute(text(f"SELECT * FROM {table} ORDER BY id"))]
                    for table in SNAPSHOT_TABLES}

    def journal(self) -> set[tuple]:
        with self.engine.connect() as connection:
            rows = connection.execute(text(
                "SELECT inspection_id, serial_id, outcome, closed_at IS NOT NULL, closed_by, released_at, rework_box_id "
                "FROM production_qc_rejected_pieces")).all()
        return {(str(_id(self.engine, inspection)), str(_id(self.engine, serial)), outcome, bool(closed), by,
                 released, box) for inspection, serial, outcome, closed, by, released, box in rows}

    def expected(self) -> set[tuple]:
        def key(value):
            return str(_id(self.engine, value))
        return {(key(self.i1), key(self.s[0]), None, False, None, None, None),
                (key(self.i1), key(self.s[1]), None, False, None, None, None),
                (key(self.i2), key(self.s[2]), "scrapped", True, "Мастер", None, None),
                (key(self.i3), key(self.s[3]), None, False, None, None, None)}


def _version(engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _has_journal(engine) -> bool:
    from sqlalchemy import inspect

    return inspect(engine).has_table("production_qc_rejected_pieces")


def _run(url: str, engine, capfd) -> None:
    """The whole contract on one database at 0268 with seeded rows."""
    scenario = Scenario(engine)
    before = scenario.snapshot()

    # Refusals first: nothing written, still at 0268.
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_inspections SET rejected = 3 WHERE id = :id"), {"id": scenario.i1})
    with pytest.raises(RuntimeError, match="число изделий «Брак» в коробке не равно браку проверки"):
        command.upgrade(_config(url), AFTER)
    assert "несходится 1" in capfd.readouterr().err
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_inspections SET rejected = 2 WHERE id = :id"), {"id": scenario.i1})
        connection.execute(text("UPDATE production_qc_decisions SET disposition = 'Ремонт' WHERE inspection_id = :id"),
                           {"id": scenario.i3})
    with pytest.raises(RuntimeError, match="«Ремонт»: 1"):
        command.upgrade(_config(url), AFTER)
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_decisions SET disposition = 'Доработка' WHERE inspection_id = :id"),
                           {"id": scenario.i3})
        connection.execute(text("UPDATE production_qc_decisions SET decided_by = ' ' WHERE inspection_id = :id"),
                           {"id": scenario.i2})
    with pytest.raises(RuntimeError, match="без автора"):
        command.upgrade(_config(url), AFTER)
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_decisions SET decided_by = 'Мастер' WHERE inspection_id = :id"),
                           {"id": scenario.i2})
    assert (_version(engine), _has_journal(engine)) == (BEFORE, False)
    assert scenario.snapshot() == before
    capfd.readouterr()

    command.upgrade(_config(url), AFTER)
    printed = capfd.readouterr().err
    assert "0269 сверка: проверок с браком 3, штук брака по проверкам 4, несходится 0" in printed
    assert "(в журнал не идёт) 1" in printed
    assert "строк создано 4 (ожидалось 4): scrapped 1, открыта 3" in printed or \
        "строк создано 4 (ожидалось 4): открыта 3, scrapped 1" in printed
    assert scenario.journal() == scenario.expected()
    assert scenario.snapshot() == before   # no serial, box, inspection, decision or task changed

    # The rules hold on the migrated database.
    with pytest.raises(IntegrityError, match="ck_production_qc_decision_disposition"):
        with engine.begin() as connection:
            connection.execute(text("UPDATE production_qc_decisions SET disposition = 'Ремонт'"))
    with pytest.raises(IntegrityError, match="ux_production_qc_rejected_piece_open|UNIQUE"):
        with engine.begin() as connection:   # an item with an open row gets no second one (from I3's inspection)
            connection.execute(text("INSERT INTO production_qc_rejected_pieces (inspection_id, serial_id) "
                                    "VALUES (:inspection, :serial)"), {"inspection": scenario.i3, "serial": scenario.s[0]})
    with pytest.raises(IntegrityError, match="ck_production_qc_rejected_piece_closed_by"):
        with engine.begin() as connection:
            connection.execute(text("UPDATE production_qc_rejected_pieces SET outcome = 'scrapped', closed_at = :at "
                                    "WHERE inspection_id = :id"), {"at": DECIDED, "id": scenario.i3})

    # Downgrade: refused while a row carries what the backfill would not rebuild (a rework rest scrapped) …
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_rejected_pieces SET outcome = 'scrapped', closed_at = :at, "
                                "closed_by = 'Мастер' WHERE inspection_id = :id"), {"at": DECIDED, "id": scenario.i3})
    with pytest.raises(RuntimeError, match="откат отменён"):
        command.downgrade(_config(url), BEFORE)
    assert _version(engine) == AFTER
    # … and done once it is open again; upgrade again rebuilds the same journal.
    with engine.begin() as connection:
        connection.execute(text("UPDATE production_qc_rejected_pieces SET outcome = NULL, closed_at = NULL, "
                                "closed_by = NULL WHERE inspection_id = :id"), {"id": scenario.i3})
    command.downgrade(_config(url), BEFORE)
    assert (_version(engine), _has_journal(engine)) == (BEFORE, False)
    with engine.begin() as connection:   # the decision CHECK is gone with it
        scenario.decide(connection, scenario.i1, "Ремонт")
        connection.execute(text("DELETE FROM production_qc_decisions WHERE inspection_id = :id"), {"id": scenario.i1})
    command.upgrade(_config(url), AFTER)
    assert scenario.journal() == scenario.expected()
    _runtime_reads(engine, scenario)


def _runtime_reads(engine, scenario: Scenario) -> None:
    """The application's new SQL over the migrated rows (the same statements on both engines): the journal reader, the
    board's «owed» seed and undecided rejects, the conditional close, the project card's item rejects."""
    from sqlalchemy.orm import Session

    from app.modules.production.infrastructure import SqlAlchemyQcRepository, SqlAlchemyQcReviewRepository
    from app.modules.production.qc_pieces import PieceOutcome, box_reject_counts

    with engine.connect() as connection:
        boxes = {str(_id(engine, inspection)): UUID(str(_id(engine, task)).replace("-", "")) for inspection, task in
                 connection.execute(text("SELECT i.id, b.task_id FROM production_qc_inspections i "
                                         "JOIN production_boxes b ON b.id = i.box_id")).all()}

    def task(inspection):
        return boxes[str(_id(engine, inspection))]

    with Session(engine) as session:
        qc = SqlAlchemyQcRepository(session)
        pieces = qc.rejected_pieces(sorted(set(boxes.values()), key=str))
        assert sorted((piece.disposition.value if piece.disposition else "", piece.open) for piece in pieces) == \
            sorted([("", True), ("", True), ("Списание", False), ("Доработка", True)])
        assert qc.owed_task_ids() == {task(scenario.i1), task(scenario.i3)}
        assert [inspection.id for inspection, _box in qc.undecided_rejections()] == [UUID(str(_id(engine, scenario.i1))
                                                                                         .replace("-", ""))]
        uow = type("Uow", (), {"qc": qc})()
        counts = box_reject_counts(uow, [task(scenario.i1), task(scenario.i3)])
        assert (counts[task(scenario.i1)].pending, counts[task(scenario.i3)].rework) == (2, 1)
        rework = next(piece for piece in pieces if piece.open and piece.disposition is not None)
        assert qc.close_pieces(rework.inspection_id, [rework.serial_id], PieceOutcome.SCRAPPED, DECIDED, "Мастер") == 1
        assert qc.close_pieces(rework.inspection_id, [rework.serial_id], PieceOutcome.SCRAPPED, DECIDED, "Мастер") == 0
        SqlAlchemyQcReviewRepository(session).rejected_by_task(sorted(set(boxes.values()), key=str))
        session.rollback()


def test_sqlite_backfill_refusals_rules_and_downgrade(tmp_path, monkeypatch, capfd):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = f"sqlite+pysqlite:///{(tmp_path / 'erp.db').as_posix()}"
    command.upgrade(_config(url), BEFORE)
    engine = create_engine(url)
    try:
        seed(engine)
        _run(url, engine, capfd)
    finally:
        engine.dispose()


def test_an_empty_database_migrates_and_rolls_back(tmp_path, monkeypatch, capfd):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = f"sqlite+pysqlite:///{(tmp_path / 'empty.db').as_posix()}"
    command.upgrade(_config(url), AFTER)
    assert "0269 сверка: проверок с браком 0, штук брака по проверкам 0, несходится 0" in capfd.readouterr().err
    command.downgrade(_config(url), BEFORE)
    command.upgrade(_config(url), AFTER)


def test_the_seeder_at_0268_leaves_nothing_for_the_backfill_to_refuse(tmp_path, monkeypatch, capfd):
    """CI's «last migration over rows seeded at head-1» seeds inspections and decisions generically."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = f"sqlite+pysqlite:///{(tmp_path / 'seeded.db').as_posix()}"
    command.upgrade(_config(url), BEFORE)
    engine = create_engine(url)
    try:
        seed(engine)
        command.upgrade(_config(url), AFTER)
        assert _version(engine) == AFTER
    finally:
        engine.dispose()


def test_the_seeder_fills_the_journal_at_0269_for_the_next_migration(tmp_path, monkeypatch):
    """Once 0269 is head-1, CI seeds it generically («last migration over rows seeded at head-1», `test_db_integrity`):
    a seeded journal row must pass every CHECK and the partial UNIQUE (an open row per item)."""
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    url = f"sqlite+pysqlite:///{(tmp_path / 'head.db').as_posix()}"
    command.upgrade(_config(url), AFTER)
    engine = create_engine(url)
    try:
        inserted = seed(engine)
        assert inserted.get("production_qc_rejected_pieces", 0) > 0
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM production_qc_rejected_pieces WHERE outcome IS NOT NULL OR closed_at IS NOT NULL "
                "OR closed_by IS NOT NULL OR rework_box_id IS NOT NULL")).scalar() == 0
    finally:
        engine.dispose()


def test_postgresql_backfill_refusals_rules_and_downgrade(monkeypatch, capfd):
    """The same contract on the production engine. Opt-in like the other PostgreSQL tests: loopback database
    erp_stock_test, the whole chain to 0268 in an isolated schema dropped afterwards."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.pool import NullPool
    from sqlalchemy.schema import CreateSchema, DropSchema

    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL migration not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_qc_pieces_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    scoped = url.update_query_dict({"options": f"-csearch_path={schema}"}).render_as_string(hide_password=False)
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    engine = create_engine(scoped, poolclass=NullPool)
    try:
        command.upgrade(_config(scoped), BEFORE)
        seed(engine)
        _run(scoped, engine, capfd)
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
