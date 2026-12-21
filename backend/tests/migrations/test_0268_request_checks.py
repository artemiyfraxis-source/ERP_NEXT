"""Migration 0268 (walk 21.12.2026, RQ-16): request prices ≥ 0 and planned date ≥ deadline in the database.

Old rows that break a rule are marked `legacy_unchecked` and keep moving through their statuses (the UPDATE of a
hand-off passes); new rows are refused; nothing else changes; the downgrade removes the column and the checks."""

import sqlite3
from datetime import datetime
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.modules.requests.application import HandoffRequestsCommand, handoff_requests
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from tests.factories import Actor

AFTER = "0268_request_checks"
BEFORE = "0267_document_print_duplex"
INSERT = (
    "INSERT INTO requests (id, legacy_id, creation_key, creation_index, creation_fingerprint, designation, status,"
    " version, created_at, actor_id, actor_name, actor_department, task_type, priority, purpose, delivery_point, name,"
    " item_type, category, quantity, unit, quality_document, procurement_deadline, planned_date, price, price_with_vat)"
    " VALUES (?, ?, ?, 0, 'f', 'RND.001', 'Новый', 1, '2026-10-06 16:36:50+03:00', ?, 'Орлова', 'Инженеры', 'Закупка',"
    " 'Срочно', 'RND', 'г. Москва, ул. 6-я Радиальная, д. 17', 'Провод', 'Провод', 'Общепром', 10, 'м', 'Нет', ?, ?,"
    " ?, ?)"
)
ROWS = {  # legacy id → deadline, planned, price, price with VAT
    "SM-OK": ("2026-10-12", "2026-10-20", "5.00", "6.00"),
    "SM-NO-PRICE": ("2026-10-12", "2026-10-12", None, None),
    "SM-NEGATIVE": ("2026-10-12", "2026-10-20", "-5.00", "6.00"),
    "SM-NEGATIVE-VAT": ("2026-10-12", "2026-10-20", "5.00", "-6.00"),
    "SM-PLANNED-EARLY": ("2027-02-01", "2026-12-22", "5.00", "6.00"),
}


def _config(path: Path) -> Config:
    config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{path.as_posix()}")
    return config


@pytest.fixture()
def database(tmp_path, monkeypatch):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)
    path = tmp_path / "erp.db"
    command.upgrade(_config(path), BEFORE)
    with sqlite3.connect(path) as connection:
        for index, (legacy_id, values) in enumerate(ROWS.items()):
            connection.execute(INSERT, (f"{index + 1:032x}", legacy_id, f"k{index}", "a" * 32, *values))
    return path


def _flags(connection) -> dict[str, int]:
    return dict(connection.execute("SELECT legacy_id, legacy_unchecked FROM requests").fetchall())


def test_upgrade_marks_only_the_breaking_rows_and_changes_nothing_else(database):
    with sqlite3.connect(database) as connection:
        before = connection.execute("SELECT * FROM requests ORDER BY id").fetchall()
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        after = connection.execute("SELECT * FROM requests ORDER BY id").fetchall()
        assert _flags(connection) == {"SM-OK": 0, "SM-NO-PRICE": 0, "SM-NEGATIVE": 1, "SM-NEGATIVE-VAT": 1,
                                      "SM-PLANNED-EARLY": 1}
    assert [row[:-1] for row in after] == before  # the new column is last; every old value is kept


@pytest.mark.parametrize(("values", "check"), [
    (("2026-12-28", "2027-01-10", "-0.01", None), "ck_requests_price_not_negative"),
    (("2026-12-28", "2027-01-10", None, "-1"), "ck_requests_price_with_vat_not_negative"),
    (("2027-02-01", "2026-12-22", None, None), "ck_requests_planned_not_before_deadline"),
])
def test_a_new_row_breaking_a_rule_is_refused(database, values, check):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match=check):
            connection.execute(INSERT, (f"{99:032x}", "SM-NEW", "k99", "b" * 32, *values))


def test_a_compliant_old_row_cannot_be_turned_bad_later(database):
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("UPDATE requests SET price = -1 WHERE legacy_id = 'SM-OK'")


def test_old_breaking_requests_are_still_handed_over(database):
    command.upgrade(_config(database), AFTER)
    engine = create_engine(f"sqlite+pysqlite:///{database.as_posix()}")
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False)
        ids = tuple(UUID(f"{index:032x}") for index in (3, 4, 5))  # negative, negative VAT, planned early
        handoff_requests(
            HandoffRequestsCommand(request_ids=ids, actor=Actor(name="Петров", department="Закупки"),
                                   now=datetime(2026, 12, 21, 10, 0)),
            SqlAlchemyUnitOfWork(sessions),
        )
    finally:
        engine.dispose()
    with sqlite3.connect(database) as connection:
        moved = connection.execute(
            "SELECT legacy_id, status, version, legacy_unchecked FROM requests WHERE legacy_id IN "
            "('SM-NEGATIVE', 'SM-NEGATIVE-VAT', 'SM-PLANNED-EARLY') ORDER BY legacy_id").fetchall()
    assert moved == [("SM-NEGATIVE", "В работе", 2, 1), ("SM-NEGATIVE-VAT", "В работе", 2, 1),
                     ("SM-PLANNED-EARLY", "В работе", 2, 1)]


def test_downgrade_removes_the_column_and_upgrade_again(database):
    command.upgrade(_config(database), AFTER)
    command.downgrade(_config(database), BEFORE)
    with sqlite3.connect(database) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(requests)")}
        assert "legacy_unchecked" not in columns
        connection.execute(INSERT, (f"{99:032x}", "SM-NEW", "k99", "b" * 32, "2027-02-01", "2026-12-22", "-1", None))
        connection.execute("DELETE FROM requests WHERE legacy_id = 'SM-NEW'")
        assert connection.execute("SELECT count(*) FROM requests").fetchone()[0] == len(ROWS)
    command.upgrade(_config(database), AFTER)
    with sqlite3.connect(database) as connection:
        assert sum(_flags(connection).values()) == 3


def test_postgresql_keeps_old_rows_moving_and_refuses_new_ones():
    """PostgreSQL rechecks a CHECK on every UPDATE of the row: the flag must let a marked old row be handed over.
    Opt-in like the other PostgreSQL tests: loopback database erp_stock_test, an isolated schema dropped afterwards."""
    import os
    from uuid import uuid4

    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.pool import NullPool
    from sqlalchemy.schema import CreateSchema, DropSchema

    from app.modules.procurement.infrastructure import ProcurementLineRow
    from app.modules.requests.infrastructure import RequestRow, SqlAlchemyRequestRepository
    from app.shared.persistence import OutboxMessageRow
    from app.workflows.procurement_stage import ProcurementLineStageLookup

    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL CHECK not verified)")
    url = make_url(raw)
    if url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test":
        pytest.fail("PostgreSQL tests require loopback database erp_stock_test")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_request_checks_{uuid4().hex}"
    admin = create_engine(url, poolclass=NullPool)
    engine = create_engine(url, poolclass=NullPool, connect_args={"options": f"-csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))
    insert = text(
        "INSERT INTO requests (id, legacy_id, creation_key, creation_index, creation_fingerprint, designation, status,"
        " version, created_at, actor_id, actor_name, actor_department, task_type, priority, purpose, delivery_point,"
        " name, item_type, category, quantity, unit, quality_document, procurement_deadline, planned_date, price,"
        " legacy_unchecked) VALUES (:id, :legacy, :key, 0, 'f', 'RND.001', 'Новый', 1, now(), :actor, 'О', 'И',"
        " 'Закупка', 'Срочно', 'RND', 'Москва', 'Провод', 'Провод', 'Общепром', 10, 'м', 'Нет', '2027-02-01',"
        " '2026-12-22', :price, :flag)")
    try:
        for table in (RequestRow, OutboxMessageRow, ProcurementLineRow):
            table.__table__.create(engine)
        old = uuid4()
        with engine.begin() as connection:
            connection.execute(insert, {"id": old, "legacy": "SM-OLD", "key": "k1", "actor": uuid4(), "price": -5,
                                        "flag": True})
            connection.execute(text("UPDATE requests SET status = 'В работе', version = 2 WHERE id = :id"),
                               {"id": old})
        with pytest.raises(IntegrityError, match="ck_requests_p"):
            with engine.begin() as connection:
                connection.execute(insert, {"id": uuid4(), "legacy": "SM-NEW", "key": "k2", "actor": uuid4(),
                                            "price": -5, "flag": False})
        # The new reads of the list and of the retransfer guard (RQ-03/RQ-09) on the production engine.
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO outbox_messages (id, topic, idempotency_key, created_at, payload, attempt_count) VALUES "
                "(:id, 'procurement.requested', :key, now(), '{}', 0)"), {"id": uuid4(), "key": f"request:{old}:procurement:v2"})
        sessions = sessionmaker(bind=engine)
        with sessions() as session:
            repository = SqlAlchemyRequestRepository(session)
            assert repository.list_index("Провод") == [(old, "В работе")]
            assert repository.list_index("нет такого") == []
            assert repository.pending_procurement_transfers([old, uuid4()]) == {old: 1}
            assert [item.legacy_id for item in repository.by_ids([old])] == ["SM-OLD"]

        class Uow:
            def __enter__(self):
                self.session = sessions()
                return self

            def __exit__(self, *args):
                self.session.close()

        assert ProcurementLineStageLookup(Uow).stage_index() == {}
    finally:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
