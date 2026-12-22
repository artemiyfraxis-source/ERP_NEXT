"""Who changed a БД.ОП time norm and when (`techcard_build._norm_edits`, the «why» of an ETK revision that brings the norm,
walkthrough 21.12.2026): the queries over `audit_events` (filtered by the JSON `details` — record id, code) on SQLite and,
in CI (job migrations-pg, `ERP_TEST_POSTGRES_URL`), on PostgreSQL 16. The edit that made the PRESENT value names who
and when: a row edit, or a script's correction whose `new` is the present value; otherwise nobody."""

from __future__ import annotations

from datetime import UTC, datetime
import os
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.shared.persistence import AuditEventRow, Base
from app.workflows.techcard_build import _norm_edits

RECORD, OTHER = uuid4(), uuid4()
REFERENCES = UUID("00000000-0000-0000-0000-000000000010")


def _postgres():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (PostgreSQL read not verified)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} or url.database != "erp_stock_test" or url.query:
        pytest.fail("The test requires PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_norms_{uuid4().hex}"
    options = {"connect_timeout": 5, "hostaddr": "::1" if url.host == "::1" else "127.0.0.1",
               "options": "-cstatement_timeout=15000 -clock_timeout=10000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    with admin.begin() as connection:
        connection.execute(CreateSchema(schema))

    def drop() -> None:
        engine.dispose()
        with admin.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()
    return engine, drop


def _sqlite():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    return engine, engine.dispose


@pytest.fixture(params=["sqlite", "postgresql"])
def engine(request):
    engine, drop = _postgres() if request.param == "postgresql" else _sqlite()
    try:
        Base.metadata.create_all(engine, tables=[AuditEventRow.__table__])
        yield engine
    finally:
        drop()


def _event(event_type: str, at: datetime, who: str, details: dict) -> AuditEventRow:
    return AuditEventRow(id=uuid4(), aggregate_id=REFERENCES, event_type=event_type, actor_id=uuid4(), actor_name=who,
                         actor_department="", occurred_at=at, details=details)


def test_the_edit_that_made_the_present_norm_names_who_and_when(engine):
    rows = {str(RECORD): {"code": "SDR_X", "tPrep": "1500", "tOp": "25,00", "tMachine": "3"},
            str(OTHER): {"code": "SDR_Y", "tPrep": "120", "tOp": "7", "tMachine": "0"}}
    with Session(engine) as session:
        session.add_all([
            _event("references.tech_record_edited", datetime(2026, 12, 20, 9, tzinfo=UTC), "Петров П.",
                   {"record_id": str(RECORD), "tab": "op", "fields": ["Время подготовки, сек", "Название"]}),
            # A script's correction that made the present value (1 500 = «1500») is the newest: it names the author.
            _event("references.tech_record_value_corrected", datetime(2026, 12, 21, 9, tzinfo=UTC), "скрипт Сидоров",
                   {"tab": "op", "article": "SDR_X", "field": "Время подготовки, сек", "old": "1800", "new": "1 500",
                    "reason": "акт"}),
            # A terminal's correction whose article reads like the operation code: another base, never the operation's.
            _event("references.tech_record_value_corrected", datetime(2026, 12, 21, 13, tzinfo=UTC), "скрипт ТЕР",
                   {"tab": "ter", "article": "SDR_X", "field": "Время Операции", "old": "1", "new": "25,00", "reason": ""}),
            _event("references.tech_record_edited", datetime(2026, 12, 21, 8, tzinfo=UTC), "Иванов И.",
                   {"record_id": str(RECORD), "tab": "op", "fields": ["Время Операции"]}),
            # A newer correction to another value than the present one: who made the present one is not known.
            _event("references.tech_record_value_corrected", datetime(2026, 12, 21, 10, tzinfo=UTC), "скрипт",
                   {"tab": "op", "article": "SDR_Y", "field": "Время подготовки, сек", "old": "100", "new": "130",
                    "reason": ""}),
            _event("references.tech_record_edited", datetime(2026, 12, 19, 10, tzinfo=UTC), "Раньше",
                   {"record_id": str(OTHER), "tab": "op", "fields": ["Время подготовки, сек"]}),
            # Another base's row with the same id field, another row, an event type that is not read.
            _event("references.tech_record_edited", datetime(2026, 12, 21, 11, tzinfo=UTC), "Чужой",
                   {"record_id": str(RECORD), "tab": "ter", "fields": ["Время машины, сек/оп; сек/м"]}),
            _event("references.tech_record_edited", datetime(2026, 12, 21, 11, tzinfo=UTC), "Чужой",
                   {"record_id": str(uuid4()), "tab": "op", "fields": ["Время машины, сек/оп; сек/м"]}),
            _event("techcards.operation_record_edited", datetime(2026, 12, 21, 12, tzinfo=UTC), "Чужой",
                   {"code": "SDR_X", "records": [str(RECORD)], "fields": ["tPrep"]}),
        ])
        session.commit()
        found = _norm_edits(SimpleNamespace(session=session), rows)

    assert {field: (item["by"], item["at"][:10]) for field, item in found[str(RECORD)].items()} == {
        "tPrep": ("скрипт Сидоров", "2026-12-21"), "tOp": ("Иванов И.", "2026-12-21")}
    assert found.get(str(OTHER), {}) == {}
    assert _norm_edits(SimpleNamespace(), rows) == {}  # no journal reachable: no «who», the norm still flows
