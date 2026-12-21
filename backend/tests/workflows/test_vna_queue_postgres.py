"""Очередь стенда ВАЦ (`vna_queue`) на тех же срезах таблиц, что у реестра изделий: на SQLite, а в CI (job migrations-pg, где
`ERP_TEST_POSTGRES_URL` обязателен) на PostgreSQL 16 за читающей единицей работы GET-экранов. ЭТК — заглушка с коаксиальной
сборкой «каждое изделие»: проверяются SQL очереди (DISTINCT, подзапрос по файлам СИ, последняя попытка), а не разбор ЭТК."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (
    ProductionInstrumentFileRow, ProductionInstrumentRow, SqlAlchemyProductionReadUnitOfWork,
)
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.persistence import Base
from app.workflows.vna_queue_api import vna_queue
from tests.production.test_instrument_passport import measured_file
from tests.workflows.test_production_registry_postgres import _closure, engine, seed  # noqa: F401

NOW = datetime(2027, 11, 17, 9, tzinfo=UTC)   # замер СИ 16.11.2026 — срок контроля 16.11.2027 прошёл
COAX_DOCUMENT = {"build_config": {"coax": {"sideA": {"article": "SMA-J-1"}, "sideB": {"article": "SMA-P-2"},
                                           "vswrControl": {"mode": "all", "every": None}}},
                 "coaxVswrNorm": {"status": "ok", "vswrMax": 1.35, "bandMhz": [1000, 6000], "source": "customer",
                                  "control": {"mode": "all", "every": None}}}


def _techcards():
    card = SimpleNamespace(id=uuid4(), revision=1, status=TechcardStatus.ISSUED, document=COAX_DOCUMENT)

    class Cards:
        def get(self, _id):
            return None

        def by_key(self, _project, _index):
            return card

    class Uow:
        techcards = Cards()

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

    return Uow


@pytest.fixture
def queue(engine):  # noqa: F811
    seed(engine)
    Base.metadata.create_all(engine, tables=_closure([ProductionInstrumentFileRow.__table__, InstrumentMatingRow.__table__]))
    with Session(engine) as session:
        uploader = session.query(IdentityUserRow).first().id
        for number, status in (("СИ.006", "Действует"), ("СИ.007", "Не используется")):
            card = uuid4()
            session.add(ProductionInstrumentRow(
                id=card, version=1, inventory_number=number, name="Переход коаксиальный", instrument_type="Переход",
                kind="Принадлежность", category="ВО", status=status, article="ADP1A-35M-35F", serial_number=f"ABC-{number}"))
            session.flush()
            file = measured_file()
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=card, kind="Прочее", file_name=file.file_name, content=file.content,
                uploaded_at=datetime(2026, 11, 17, tzinfo=UTC), uploaded_by=uploader))
        session.commit()
    factory = lambda: SqlAlchemyProductionReadUnitOfWork(sessionmaker(engine, expire_on_commit=False))  # noqa: E731
    counted: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *args: counted.append(args[2]))
    return lambda: vna_queue(factory, _techcards(), None, NOW), counted


def test_queue_reads_the_waiting_units_and_the_instrument_due_on_the_real_engine(queue):
    read, _statements = queue
    body = read()
    rows = {row["number"]: row for row in body["tasks"]}
    # ПЗ-0001: принято ОТК с годным замером, «Брак» ВАЦ не ждёт — ждут два изделия «В работе»; отменённое ПЗ-0002 не в очереди.
    assert set(rows) == {"ПЗ-0001", "ПЗ-0003"}
    assert (rows["ПЗ-0001"]["waiting"], rows["ПЗ-0001"]["total"], [u["position"] for u in rows["ПЗ-0001"]["units"]]) == (2, 4, [2, 3])
    assert (rows["ПЗ-0003"]["waiting"], rows["ПЗ-0003"]["total"]) == (2, 2)
    assert rows["ПЗ-0001"]["norm_text"] == "≤ 1,35 до 6 ГГц" and body["waiting_total"] == 4
    assert [(row["inventory_number"], row["state"], row["due_on"]) for row in body["instruments"]] == [("СИ.006", "overdue", "2027-11-16")]


def test_queue_statements_are_bounded(queue):
    read, statements = queue
    statements.clear()
    read()
    assert 0 < len(statements) <= 30
