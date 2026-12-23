"""Opt-in real PostgreSQL read of the ОТК facts per КБ (`workflows/goods_qc.read_otk_facts`); isolated schema in loopback
erp_stock_test only (CI job migrations-pg — in its pytest list in check.yml).

The count runs in the database: GROUP BY over `current_box_id IS NOT NULL` and over the columns of the latest attempt
(outer join to max(attempt)), which PostgreSQL checks and types differently from SQLite.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import SqlAlchemyProductionRepository
from app.shared.persistence import create_schema
from app.workflows.goods_qc import OtkFacts, read_otk_facts
from tests.workflows.test_production_intake import INSPECTOR, _pieces, _task

DEFER_FOREIGN_KEYS = """
    SELECT format('ALTER TABLE %I.%I ALTER CONSTRAINT %I DEFERRABLE INITIALLY DEFERRED', n.nspname, r.relname, c.conname)
    FROM pg_constraint c JOIN pg_class r ON r.oid = c.conrelid JOIN pg_namespace n ON n.oid = r.relnamespace
    WHERE c.contype = 'f' AND n.nspname = current_schema()
"""


@pytest.fixture
def engine():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (ОТК facts not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("ОТК facts tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_goods_qc_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    result = create_engine(url, poolclass=NullPool,
                           connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(result)
        with result.begin() as connection:  # as in production: migrations/env.py makes every foreign key deferred
            for statement in connection.scalars(text(DEFER_FOREIGN_KEYS)).all():
                connection.execute(text(statement))
        yield result
    finally:
        result.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def test_otk_facts_are_counted_by_postgresql(engine):
    use_as_is, rework, scrap = "Использовать как есть", "Доработка", "Списание"
    with Session(engine) as session:
        session.add(IdentityUserRow(id=INSPECTOR, login="otk", email="otk@example.test", name="Контролёр", department="ОТК", role="qc"))
        session.flush()
        tasks = SqlAlchemyProductionRepository(session)
        first, second = _task("708К.4", "КБ1", 8, number="ПЗ-1"), _task(" 708к.4 ", " кб1 ", 2, number="ПЗ-2")
        cancelled = _task("708К.4", "КБ3", 1, number="ПЗ-3", status=ProductionStatus.CANCELLED)
        other = _task("709К.1", "КБ1", 1, number="ПЗ-4")
        other_cancelled = _task("709К.1", "КБ1", 2, number="ПЗ-5", status=ProductionStatus.CANCELLED)
        for task in (first, second, cancelled, other, other_cancelled):
            tasks.add(task)
        session.flush()
        _pieces(session, first,
                ("Принято ОТК", True, ()), ("Сдано на ГП", True, ()), ("Сдано на ГП", False, ()),
                ("В работе", False, (("rejected", use_as_is),)), ("На доработке", False, (("rejected", rework),)),
                ("Брак", True, (("rejected", scrap),)), ("В работе", False, (("accepted", None), ("open", None))),
                ("В работе", False, (("rework", None), ("accepted", None))))
        _pieces(session, second, ("Брак", True, ()), ("В работе", False, ()))
        _pieces(session, cancelled, ("Брак", False, ()))
        _pieces(session, other, ("Принято ОТК", True, ()))
        _pieces(session, other_cancelled, ("Принято ОТК", True, ()), ("Брак", False, (("rejected", None),)))
        session.commit()
        assert read_otk_facts(session, {"708К.4"}) == {"708К.4|КБ1": OtkFacts(accepted=4, rework=1, rejected=2, undecided=3)}
        assert read_otk_facts(session, {"708К.4", "709К.1"}) == {
            "708К.4|КБ1": OtkFacts(accepted=4, rework=1, rejected=2, undecided=3), "709К.1|КБ1": OtkFacts(accepted=1, cancelled=2)}
        assert read_otk_facts(session, {"999К.9"}) == {}
