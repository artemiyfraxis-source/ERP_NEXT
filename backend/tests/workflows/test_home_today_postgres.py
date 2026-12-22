"""Главная на настоящем PostgreSQL (job migrations-pg, отдельная схема в loopback erp_stock_test); без него те же сценарии
идут на SQLite.

Проверяется то, чего SQLite не покажет: запросы групп выполняются на PostgreSQL, а сорвавшийся запрос одной группы —
он обрывает транзакцию — не роняет соседние."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionOperationRow, ProductionQcDecisionRow, ProductionQcInspectionRow, ProductionTaskRow,
)
from app.workflows import home_today_api
from tests.factories import Actor
from tests.workflows.test_home_today_api import NOW, TODAY, URL, _as, fill, kit, kitsets, plan, receiving, shipment, wired


@pytest.fixture()
def home(tmp_path):
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'home.db').as_posix()}")
        with wired(engine) as found:
            yield found
        engine.dispose()
        return
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Home page tests require PostgreSQL on loopback, database erp_stock_test, no URL options")
    url = url.set(drivername="postgresql+psycopg")
    schema = f"erp_home_{uuid4().hex}"
    options = {"connect_timeout": 5, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        with wired(engine) as found:
            yield found
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def _seed(seed):
    kitsets("708К.2")
    seed(plan("708К.2", TODAY + timedelta(days=2)), *shipment("ОТГ-1", "Упакована", TODAY, project="614К.1"),
         receiving("В пути", "ЧипДип", TODAY), receiving("Принято", "ЧипДип"), receiving("Карантин", "Ромашка"),
         *(kit(f"REQ.26.000000{n}", "Новая", TODAY + timedelta(days=9 - n) if n < 4 else None, item=str(n)) for n in range(1, 6)))


def test_every_group_reads_on_this_database(home):
    client, seed, _statements = home
    _seed(seed)
    buyer = Actor(name="Петров", department="Снабжение")
    seed(fill(ProcurementLineRow, status="В пути", buyer_id=buyer.id, buyer_name=buyer.name, project_reference="614К.1",
              request_date=date(2026, 12, 4), planned_date=date(2027, 6, 1), created_at=datetime(2026, 12, 4, 9),
              calculated_quantity=10, calculated_unit="шт", calculated_name="Разъём SMA", legacy_id="SM-1", supplier="ООО А",
              paid_at=datetime(2026, 12, 1, 10), expected_arrival=TODAY + timedelta(days=1)))
    _as({}, level="superadmin")
    quick, later = client.get(URL).json(), client.get(f"{URL}/projects").json()
    assert quick["failed"] == [] == later["failed"]
    found = {row["key"]: row for row in (*quick["rows"], *later["rows"])}
    # Ближайший срок — первым, заявки без срока — в конце, на обеих базах одинаково.
    assert [item["title"] for item in found["kit_pick"]["items"]] == ["614К.1 · КБ3", "614К.1 · КБ2", "614К.1 · КБ1"]
    assert found["kit_pick"]["more"] == 2
    assert found["receiving_wait"]["count"] == found["receiving_quarantine"]["count"] == found["receiving_to_stock"]["count"] == 1
    assert found["deadlines_hot"]["items"][0]["title"] == "708К.2"
    app.dependency_overrides[home_today_api.authenticated_principal] = lambda: home_today_api.Principal(
        actor=buyer, email="p@example.test", roles=frozenset({"tech_lead"}), permissions={"procurement": "edit"})
    [row] = client.get(f"{URL}/projects").json()["rows"]
    assert row["key"] == "buy_arrive" and row["items"][0]["date"] == (TODAY + timedelta(days=1)).isoformat()


def test_an_aborted_query_takes_only_its_own_group(home, monkeypatch):
    client, seed, _statements = home
    _seed(seed)

    def broken_receiving(session, _today):
        session.execute(text("SELECT * FROM no_such_table"))

    def broken_shop(_request, uow, *_args):
        uow.session.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(home_today_api, "_receiving", broken_receiving)
    monkeypatch.setattr(home_today_api, "_shop", broken_shop)
    _as({}, level="superadmin")
    quick, later = client.get(URL), client.get(f"{URL}/projects")
    assert (quick.status_code, later.status_code) == (200, 200)
    assert [item["group"] for item in quick.json()["failed"]] == ["Приёмка"]
    assert {"qc_boxes", "kit_pick", "ship_out"} <= {row["key"] for row in quick.json()["rows"]}
    assert [item["group"] for item in later.json()["failed"]] == ["Цех"]
    assert "deadlines_hot" in {row["key"] for row in later.json()["rows"]}


def test_undecided_rejections_come_with_their_box_in_two_queries(home):
    _client, seed, statements = home
    user = fill(IdentityUserRow, name="Контролёр")
    task = fill(ProductionTaskRow, number="ПЗ-0901", project="614К.1", item="1")
    seed(user, task)
    operation = fill(ProductionOperationRow, task_id=task.id, position=1)
    seed(operation)
    boxes = [fill(ProductionBoxRow, task_id=task.id, operation_id=operation.id, operator_id=user.id, item="1", quantity=5,
                  consumed=0, reserved=0, status="Закрыта оператором", number=f"00000{n}-1") for n in range(4)]
    seed(*boxes)
    inspections = [fill(ProductionQcInspectionRow, box_id=box.id, inspector_id=user.id, accepted=4, rejected=1 if n else 0,
                        defect_number=f"Б-{n}", inspected_at=NOW + timedelta(minutes=n)) for n, box in enumerate(boxes)]
    seed(*inspections)
    seed(fill(ProductionQcDecisionRow, inspection_id=inspections[1].id, disposition="Списание"))
    with app.state.production_read_uow_factory() as uow:
        statements.clear()
        found = uow.qc.undecided_rejections()
        assert len([text_ for text_ in statements if "SELECT" in text_]) == 2
        # Тот же список, что давало чтение «всё, потом решение и коробка каждой».
        assert [item for item, _box in found] == [item for item in uow.qc.list_rejections() if uow.qc.decision_for(item.id) is None]
    assert [(item.defect_number, box.id) for item, box in found] == [("Б-3", boxes[3].id), ("Б-2", boxes[2].id)]
