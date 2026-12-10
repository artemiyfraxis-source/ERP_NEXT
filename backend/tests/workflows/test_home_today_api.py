"""Главная «Сегодня» (RD5a): строки «Мои дела» по правам — счёт, ближайшая дата, куда вести; чужое не считается."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, Uuid, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import build_identity_uow_factory, build_operations_uow_factory, build_production_read_uow_factory
from app.main import app
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.infrastructure import ProductionInstrumentRow, ProductionPlanProjectRow
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.shared.clock import MOSCOW, moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=MOSCOW)  # четверг
TODAY = NOW.date()
URL = "/api/today"
STOREKEEPER = {"receiving": "edit", "warehouse": "edit", "fulfillment": "edit", "handout": "edit",
               "shipping_goods": "edit", "procurement": "view", "projects": "view"}
MANAGER = {"projects": "edit", "production": "view", "shipping": "edit", "techcards": "view"}


def fill(model, **fields):
    """Строка со всеми NOT NULL колонками без значения по умолчанию, заполненными по типу."""
    values = {}
    for column in model.__table__.columns:
        if column.nullable or column.default is not None or column.server_default is not None:
            continue
        kind = column.type
        values[column.name] = (
            uuid4() if isinstance(kind, Uuid) else 1 if isinstance(kind, Integer) else False if isinstance(kind, Boolean)
            else Decimal(0) if isinstance(kind, Numeric) else [] if isinstance(kind, JSON)
            else NOW if isinstance(kind, DateTime) else TODAY if isinstance(kind, Date) else uuid4().hex if column.unique else "x"
        )
    values.update(fields)
    return model(**values)


def _as(permissions, level="foreman"):
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Сидорова", department="Склад"), email="s@example.test", roles=frozenset({level}),
        permissions=permissions,
    )


@pytest.fixture()
def env():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    app.state.production_read_uow_factory = build_production_read_uow_factory(engine)
    app.state.operations_uow_factory = build_operations_uow_factory(engine)
    app.state.identity_uow_factory = build_identity_uow_factory(engine)
    app.dependency_overrides[moscow_now] = lambda: NOW

    def seed(*rows):
        with sessions() as session:
            session.add_all(rows)
            session.commit()

    yield TestClient(app), seed
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(moscow_now, None)
    for name in ("production_read_uow_factory", "operations_uow_factory", "identity_uow_factory"):
        delattr(app.state, name)
    engine.dispose()


def rows(client):
    response = client.get(URL)
    assert response.status_code == 200, response.text
    return {row["key"]: row for row in response.json()["rows"]}


def receiving(status, supplier, expected=None, emitted=False):
    return fill(ReceivingLineRow, status=status, supplier=supplier, expected_arrival=expected,
                warehouse_event_emitted=emitted, created_at=NOW, version=1)


def kit(number, status, deadline=None, project="614К.1", item="2", purpose="x"):
    return fill(FulfillmentRequestRow, number=number, status=status, deadline=deadline, project_key=project,
                item_index=item, purpose=purpose, created_at=NOW, version=1)


def plan(project, deadline=None, terminal=False):
    return fill(ProductionPlanProjectRow, project=project, deadline=deadline, terminal=terminal, status="Новый",
                customer="ООО «Демо»", imported_at=NOW)


def test_storekeeper_sees_receiving_and_kitting_with_the_nearest_date(env):
    client, seed = env
    seed(
        receiving("В пути", "ЧипДип", TODAY + timedelta(days=1)),
        receiving("Ожидание", "Компэл", TODAY + timedelta(days=3)),
        receiving("Карантин", "Ромашка"),
        receiving("Принято", "ЧипДип", emitted=False),
        receiving("Принято", "ЧипДип", emitted=True),
        receiving("Архив ВК", "ЧипДип"),
        kit("REQ.26.0000002", "Новая", TODAY + timedelta(days=6), item="1"),
        kit("REQ.26.0000003", "Недоукомплектован", TODAY + timedelta(days=10)),
        kit("REQ.26.0000004", "Готов к выдаче", TODAY - timedelta(days=1), item="3"),
        kit("REQ.26.0000005", "КБ Выдана", item="4"),
    )
    _as(STOREKEEPER)
    found = rows(client)
    assert found["receiving_wait"]["count"] == 2
    assert found["receiving_wait"]["date"] == (TODAY + timedelta(days=1)).isoformat()
    assert found["receiving_wait"]["hint"] == "ЧипДип, Компэл"
    assert found["receiving_wait"]["section"] == "receiving"
    assert found["receiving_quarantine"]["count"] == 1
    assert found["receiving_to_stock"]["count"] == 1
    assert found["kit_pick"]["count"] == 2 and found["kit_pick"]["date"] == (TODAY + timedelta(days=6)).isoformat()
    assert found["kit_issue"]["count"] == 1 and found["kit_issue"]["overdue"] is True
    assert found["kit_issue"]["hint"] == "614К.1 · КБ3" and found["kit_issue"]["section"] == "kitting"
    assert found["ship_out"]["count"] == 0
    # Проекты он только читает — сроки проектов, техкарты, ОТК и админские строки не считаются.
    assert not {"deadlines_hot", "no_deadline", "etk_draft", "qc_boxes", "jobs_failed", "login_locks"} & set(found)


def test_a_reader_gets_no_rows(env):
    client, seed = env
    seed(receiving("В пути", "ЧипДип"), kit("REQ.26.0000002", "Новая"))
    _as({"receiving": "view", "fulfillment": "view", "handout": "view", "warehouse": "view"}, level="operator")
    assert rows(client) == {}


def test_kitting_rows_follow_their_own_keys(env):
    client, seed = env
    seed(kit("REQ.26.0000002", "Новая"), kit("REQ.26.0000004", "Укомплектован", project=None, item=None, purpose="708К.2 / КБ1"))
    _as({"handout": "edit", "fulfillment": "view"})
    found = rows(client)
    assert set(found) == {"kit_issue"} and found["kit_issue"]["count"] == 1
    # Старая заявка без ключа проекта названа своим назначением.
    assert found["kit_issue"]["hint"] == "708К.2 / КБ1"


def test_manager_sees_burning_deadlines_and_projects_without_one(env):
    client, seed = env
    seed(
        plan("708К.2", TODAY + timedelta(days=3)),   # 3 рабочих дня
        plan("713К.4", TODAY - timedelta(days=2)),   # просрочен
        plan("621К.2", TODAY + timedelta(days=40)),  # не горит
        plan("663К.1"),                              # без дедлайна
        plan("500К.1", TODAY, terminal=True),        # закрыт
    )
    _as(MANAGER, level="pm")
    found = rows(client)
    assert found["deadlines_hot"]["count"] == 2
    assert found["deadlines_hot"]["hint"] == "713К.4, 708К.2"
    assert found["deadlines_hot"]["overdue"] is True
    assert found["deadlines_hot"]["section"] == "prodplan"
    assert found["no_deadline"]["count"] == 1 and found["no_deadline"]["params"] == {"project": "663К.1"}
    assert found["ship_data"]["count"] == 0
    assert "etk_draft" not in found and "ship_out" not in found


def test_burning_deadlines_lead_to_projects_without_the_plan_right(env):
    client, seed = env
    seed(plan("708К.2", TODAY + timedelta(days=1)))
    _as({"projects": "edit"}, level="pm")
    assert rows(client)["deadlines_hot"]["section"] == "projects"


def test_technologist_sees_draft_cards_and_projects_without_a_card(env):
    client, seed = env
    seed(
        plan("708К.2", TODAY + timedelta(days=20)),
        plan("713К.4", TODAY + timedelta(days=30)),
        fill(ProjectTechcardRow, project="708К.2", item_index="КБ1", status="Черновик", deadline=TODAY + timedelta(days=5),
             project_key="708К.2", revision=1, version=1, created_at=NOW, updated_at=NOW),
        fill(ProjectTechcardRow, project="614К.1", item_index="КБ2", status="Выдана", project_key="614К.1",
             revision=1, version=1, created_at=NOW, updated_at=NOW),
    )
    _as({"techcards": "edit", "projects": "view"}, level="tech_lead")
    found = rows(client)
    assert found["etk_draft"]["count"] == 1 and found["etk_draft"]["hint"] == "708К.2 · КБ1"
    assert found["etk_draft"]["section"] == "techcards"
    assert found["no_techcard"]["count"] == 1 and found["no_techcard"]["params"] == {"project": "713К.4"}
    assert "deadlines_hot" not in found


def test_quality_sees_instruments_whose_verification_runs_out(env):
    client, seed = env
    seed(
        fill(ProductionInstrumentRow, inventory_number="СИ.001", name="Анализатор цепей", kind="Средство измерений",
             status="Действует", verification_due=NOW + timedelta(days=10), verification_number="1", verified_at=NOW - timedelta(days=300), version=1),
        fill(ProductionInstrumentRow, inventory_number="СИ.002", name="Штангенциркуль", kind="Средство измерений",
             status="Действует", verification_due=NOW + timedelta(days=90), verification_number="2", verified_at=NOW - timedelta(days=300), version=1),
        fill(ProductionInstrumentRow, inventory_number="СИ.003", name="Мультиметр", kind="Средство измерений",
             status="Не используется", verification_due=NOW - timedelta(days=1), verification_number="3", verified_at=NOW - timedelta(days=300), version=1),
    )
    _as({"quality": "edit"})
    found = rows(client)
    assert found["instruments_due"]["count"] == 1
    assert found["instruments_due"]["hint"] == "СИ.001 Анализатор цепей"
    assert (found["instruments_due"]["section"], found["instruments_due"]["params"]) == ("references", {"tab": "ob_measuring"})
    assert found["qc_boxes"]["count"] == 0


def test_administrator_rows_answer_on_an_empty_base(env):
    client, _seed = env
    _as({}, level="superadmin")
    found = rows(client)
    assert found["login_locks"]["count"] == 0 and found["login_locks"]["section"] == "staff"
    assert found["jobs_failed"]["section"] == "operations"
    assert {"receiving_wait", "kit_pick", "deadlines_hot", "etk_draft", "instruments_due"} <= set(found)
