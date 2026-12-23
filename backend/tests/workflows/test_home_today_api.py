"""Главная «Сегодня» (RD5a): строки «Мои дела» по правам — счёт, ближайшая дата, куда вести; чужое не считается."""

from datetime import date, datetime, timedelta
from contextlib import contextmanager
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, Uuid, create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import (
    build_fulfillment_uow_factory, build_identity_uow_factory, build_operations_uow_factory,
    build_production_read_uow_factory, build_production_uow_factory, build_shipping_uow_factory,
    build_techcards_uow_factory,
)
from app.main import app
from app.workflows import home_today_api
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.infrastructure import ProductionInstrumentRow, ProductionPlanProjectRow
from app.modules.production.plan import PLAN_KINDS, PlanEvent
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.shipping.domain import FinishedGood, MoveContext
from app.modules.shipping.infrastructure import ShipmentLineRow, ShipmentRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.shared.clock import SHOP_TZ, shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401  (fixture)

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=SHOP_TZ)  # четверг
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
    with wired(engine) as found:
        yield found
    engine.dispose()


@contextmanager
def wired(engine):
    """Приложение на этой базе (схема создаётся здесь): клиент, запись строк, журнал SQL. PostgreSQL-тест берёт его же."""
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factories = {
        "production_uow_factory": build_production_uow_factory(engine),
        "production_read_uow_factory": build_production_read_uow_factory(engine),
        "operations_uow_factory": build_operations_uow_factory(engine),
        "identity_uow_factory": build_identity_uow_factory(engine),
        "techcards_uow_factory": build_techcards_uow_factory(engine),
        "fulfillment_uow_factory": build_fulfillment_uow_factory(engine),
        "shipping_uow_factory": build_shipping_uow_factory(engine),
    }
    saved = {name: getattr(app.state, name, None) for name in factories}
    for name, factory in factories.items():
        setattr(app.state, name, factory)
    app.dependency_overrides[shop_now] = lambda: NOW
    statements: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))

    def seed(*rows):
        with sessions() as session:
            for row in rows:  # по порядку: связей ORM между строками нет, PostgreSQL проверит внешние ключи
                session.add(row)
                session.flush()
            session.commit()

    yield TestClient(app), seed, statements
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    for name, value in saved.items():
        if value is None:
            delattr(app.state, name)
        else:
            setattr(app.state, name, value)


def rows(client):
    """Обе части главной: быстрые строки и (когда сервер их обещал) проекты и техкарты."""
    response = client.get(URL)
    assert response.status_code == 200, response.text
    body = response.json()
    found = {row["key"]: row for row in body["rows"]}
    if body["later"]:
        later = client.get(f"{URL}/projects")
        assert later.status_code == 200, later.text
        found.update({row["key"]: row for row in later.json()["rows"]})
    return found


def receiving(status, supplier, expected=None, emitted=False):
    return fill(ReceivingLineRow, status=status, supplier=supplier, expected_arrival=expected,
                warehouse_event_emitted=emitted, created_at=NOW, version=1)


def kit(number, status, deadline=None, project="614К.1", item="2", purpose="x"):
    return fill(FulfillmentRequestRow, number=number, status=status, deadline=deadline, project_key=project,
                item_index=item, purpose=purpose, created_at=NOW, version=1)


def plan(project, deadline=None, terminal=False, status="Новый"):
    return fill(ProductionPlanProjectRow, project=project, deadline=deadline, terminal=terminal, status=status,
                customer="ООО «Демо»", imported_at=NOW)


def kitsets(*projects):
    """Карточки проектов («Проекты»): по одной КБ на проект, тираж 10."""
    with app.state.techcards_uow_factory() as uow:
        for project in projects:
            uow.kitsets.save(Kitset(project=project, customer="ООО «Демо»", calc_source="", updated_at=NOW,
                                    updated_by="Технолог", created_at=NOW,
                                    assemblies=(KitAssembly(index="КБ1", name="Жгут", run=Decimal("10")),)))
        uow.commit()


def journal(*events):
    with app.state.production_uow_factory() as uow:
        for item in events:
            uow.plan_events.add(item)
        uow.commit()


def deadline_set(project, day):
    return PlanEvent(project, NOW - timedelta(days=1), "Менеджер", PLAN_KINDS["deadline"], deadline=day)


def cancelled(project):
    return PlanEvent(project, NOW - timedelta(days=1), "Менеджер", PLAN_KINDS["status"], value="Отменён")


def shipped_before_erp(project):
    good = FinishedGood.create(project=project, item_index="КБ1", customer="ООО «Демо»", article="", name="Жгут",
                               ordered=Decimal("10"), unit="шт").ship_before_erp(Decimal("10"))
    with app.state.shipping_uow_factory() as uow:
        uow.goods.add(good, MoveContext(actor="Кладовщик", occurred_at=NOW))
        uow.commit()


def test_storekeeper_sees_receiving_and_kitting_with_the_nearest_date(env):
    client, seed, _statements = env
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
    # «Ожидание» уже лежит — принимать; «В пути» на завтра — только ждать, без кнопки, но с днём прихода.
    assert found["receiving_wait"]["count"] == 1 and found["receiving_wait"]["hint"] == "Компэл"
    assert found["receiving_wait"]["section"] == "receiving"
    coming = found["receiving_expected"]
    assert (coming["count"], coming["action"], coming["items"][0]["title"]) == (1, "", "ЧипДип")
    assert coming["items"][0]["date"] == (TODAY + timedelta(days=1)).isoformat()
    assert found["receiving_quarantine"]["count"] == 1
    assert found["receiving_to_stock"]["count"] == 1
    assert found["kit_pick"]["count"] == 2 and found["kit_pick"]["date"] == (TODAY + timedelta(days=6)).isoformat()
    assert found["kit_issue"]["count"] == 1 and found["kit_issue"]["overdue"] is True
    assert found["kit_issue"]["hint"] == "614К.1 · КБ3" and found["kit_issue"]["section"] == "kitting"
    assert found["ship_out"]["count"] == 0
    # Проекты он только читает — сроки проектов, техкарты, ОТК и админские строки не считаются.
    assert not {"deadlines_hot", "no_deadline", "etk_draft", "qc_boxes", "jobs_failed", "login_locks"} & set(found)


def test_a_reader_gets_no_rows(env):
    client, seed, _statements = env
    seed(receiving("В пути", "ЧипДип"), kit("REQ.26.0000002", "Новая"))
    _as({"receiving": "view", "fulfillment": "view", "handout": "view", "warehouse": "view"}, level="operator")
    assert rows(client) == {}


def test_kitting_rows_follow_their_own_keys(env):
    client, seed, _statements = env
    seed(kit("REQ.26.0000002", "Новая"), kit("REQ.26.0000004", "Укомплектован", project=None, item=None, purpose="708К.2 / КБ1"))
    _as({"handout": "edit", "fulfillment": "view"})
    found = rows(client)
    assert set(found) == {"kit_issue"} and found["kit_issue"]["count"] == 1
    # Старая заявка без ключа проекта названа своим назначением.
    assert found["kit_issue"]["hint"] == "708К.2 / КБ1"


def test_manager_counts_projects_by_the_journal_the_registry_and_the_stage(env):
    client, seed, _statements = env
    kitsets("708К.2", "713К.4", "621К.2", "663К.1", "500К.1", "555К.1", "777К.1", "888К.1")
    seed(
        plan("708К.2", TODAY + timedelta(days=7)),   # 5 рабочих дней (пт 11, пн 14 … чт 17) — горит
        plan("713К.4", TODAY - timedelta(days=2)),   # просрочен
        plan("621К.2", TODAY + timedelta(days=40)),  # не горит
        plan("663К.1"),                              # без дедлайна
        plan("500К.1", TODAY, terminal=True, status="Отменён"),  # закрыт реестром
        plan("555К.1", TODAY - timedelta(days=5)),   # отменён в ERP журналом
        plan("777К.1", TODAY - timedelta(days=10)),  # отгружен — просрочка ему уже не горит
        # 888К.1 — проект из расчёта без строки реестра: дедлайн записан журналом
    )
    journal(cancelled("555К.1"), deadline_set("888К.1", TODAY + timedelta(days=1)),
            deadline_set("621К.2", TODAY + timedelta(days=60)))
    shipped_before_erp("777К.1")
    _as(MANAGER, level="pm")
    found = rows(client)
    assert found["deadlines_hot"]["count"] == 3
    assert found["deadlines_hot"]["hint"] == "713К.4, 888К.1, 708К.2"
    assert found["deadlines_hot"]["overdue"] is True
    assert found["deadlines_hot"]["section"] == "prodplan"
    assert found["no_deadline"]["count"] == 1 and found["no_deadline"]["params"] == {"project": "663К.1"}
    assert found["ship_data"]["count"] == 0
    assert "etk_draft" not in found and "ship_out" not in found


def test_a_journal_deadline_takes_a_project_out_of_without_deadline(env):
    client, seed, _statements = env
    kitsets("663К.1")
    seed(plan("663К.1"))
    journal(deadline_set("663К.1", TODAY + timedelta(days=30)))
    _as({"projects": "edit"}, level="pm")
    found = rows(client)
    assert found["no_deadline"]["count"] == 0 and found["deadlines_hot"]["count"] == 0


def test_burning_deadlines_lead_to_projects_without_the_plan_right(env):
    client, seed, _statements = env
    kitsets("708К.2")
    seed(plan("708К.2", TODAY + timedelta(days=1)))
    _as({"projects": "edit"}, level="pm")
    assert rows(client)["deadlines_hot"]["section"] == "projects"


def test_technologist_sees_draft_cards_and_open_projects_without_a_card(env):
    client, seed, _statements = env
    kitsets("708К.2", "713К.4", "555К.1", "999К.1")
    seed(
        plan("708К.2", TODAY + timedelta(days=20)),
        plan("713К.4", TODAY + timedelta(days=30)),
        fill(ProjectTechcardRow, project="708К.2", item_index="КБ1", status="Черновик", deadline=TODAY + timedelta(days=5),
             project_key="708К.2", revision=1, version=1, created_at=NOW, updated_at=NOW),
        fill(ProjectTechcardRow, project="555К.1", item_index="КБ1", status="Черновик", project_key="555К.1",
             revision=1, version=1, created_at=NOW, updated_at=NOW),
        fill(ProjectTechcardRow, project="614К.1", item_index="КБ2", status="Выдана", project_key="614К.1",
             revision=1, version=1, created_at=NOW, updated_at=NOW),
    )
    # 555К.1 отменён — его черновик не ждёт; 999К.1 — проект из расчёта без строки реестра и без карты.
    journal(cancelled("555К.1"))
    _as({"techcards": "edit", "projects": "view"}, level="tech_lead")
    found = rows(client)
    assert found["etk_draft"]["count"] == 1 and found["etk_draft"]["hint"] == "708К.2 · КБ1"
    assert found["etk_draft"]["section"] == "techcards"
    assert found["no_techcard"]["count"] == 2 and found["no_techcard"]["hint"] == "713К.4, 999К.1"
    assert "deadlines_hot" not in found


def test_quality_sees_instruments_whose_verification_runs_out(env):
    client, seed, _statements = env
    seed(
        fill(ProductionInstrumentRow, inventory_number="СИ.001", name="Анализатор цепей", kind="Средство измерений",
             status="Действует", verification_due=NOW + timedelta(days=10), verification_number="1", verified_at=NOW - timedelta(days=300), version=1),
        fill(ProductionInstrumentRow, inventory_number="СИ.002", name="Штангенциркуль", kind="Средство измерений",
             status="Действует", verification_due=NOW + timedelta(days=90), verification_number="2", verified_at=NOW - timedelta(days=300), version=1),
        fill(ProductionInstrumentRow, inventory_number="СИ.003", name="Мультиметр", kind="Средство измерений",
             status="Не используется", verification_due=NOW - timedelta(days=1), verification_number="3", verified_at=NOW - timedelta(days=300), version=1),
    )
    _as({"quality": "edit", "production": "view"})
    found = rows(client)
    assert found["instruments_due"]["count"] == 1
    assert found["instruments_due"]["hint"] == "СИ.001 Анализатор цепей"
    assert (found["instruments_due"]["section"], found["instruments_due"]["params"]) == ("references", {"tab": "ob_measuring"})
    assert found["qc_boxes"]["count"] == 0


def test_administrator_rows_answer_on_an_empty_base(env):
    client, _seed, _statements = env
    _as({}, level="superadmin")
    found = rows(client)
    assert found["login_locks"]["count"] == 0 and found["login_locks"]["section"] == "staff"
    assert found["jobs_failed"]["section"] == "operations"
    assert {"receiving_wait", "kit_pick", "deadlines_hot", "etk_draft", "instruments_due"} <= set(found)


def shipment(number, status, deadline=None, project="", item="КБ1", **fields):
    row = fill(ShipmentRow, number=number, status=status, deadline=deadline, version=1, created_at=NOW, **fields)
    lines = []
    if project:
        good = FinishedGood.create(project=project, item_index=item, customer="ООО «Демо»", article="", name="Жгут",
                                   ordered=Decimal("10"), unit="шт")
        with app.state.shipping_uow_factory() as uow:
            uow.goods.add(good)
            uow.commit()
        lines.append(fill(ShipmentLineRow, shipment_id=row.id, finished_good_id=good.id, position=1, project=project,
                          item_index=item, requested=Decimal(1), picked=Decimal(1)))
    return row, *lines


READY = {"receiver": "ООО «Демо»", "phone": "+7 900 000-00-00", "shipping_point": "Москва", "terms": "САМОВЫВОЗ",
         "carrier": "", "upd_type": "ЭДО", "upd_number": "17", "upd_url": "https://example.test/upd.pdf"}


def test_shipments_split_between_the_storekeeper_and_the_manager(env):
    client, seed, _statements = env
    seed(
        *shipment("ОТГ-1", "Упакована", TODAY + timedelta(days=2), project="614К.1", **{**READY, "upd_number": "", "upd_url": ""}),
        *shipment("ОТГ-2", "Новая", TODAY, project="591К.3"),
        *shipment("ОТГ-3", "Упакована", TODAY + timedelta(days=1), project="708К.2", **READY),
        *shipment("ОТГ-4", "Отгружена", TODAY - timedelta(days=3), project="713К.4"),
    )
    _as({"shipping_goods": "edit", "shipping": "edit"}, level="storekeeper")
    found = rows(client)
    assert found["ship_out"]["count"] == 2 and found["ship_out"]["hint"] == "591К.3, 708К.2"
    # Several projects: the board, not the view the storekeeper left the screen on.
    assert found["ship_out"]["params"] == {"view": "board"}
    assert found["ship_out"]["extra"] == "на сегодня 1" and found["ship_out"]["date"] == TODAY.isoformat()
    assert found["ship_data"]["count"] == 1 and found["ship_data"]["hint"] == "614К.1"
    assert found["ship_data"]["extra"].startswith("нет: ")


def test_reads_stay_a_handful_of_statements_whatever_the_data(env):
    """Без чтений «по строке»: число запросов не растёт с числом отправок, заявок и строк приёмки."""
    client, seed, statements = env

    def count(permissions, level):
        _as(permissions, level=level)
        statements.clear()
        rows(client)
        return len(statements)

    store = {**STOREKEEPER, "shipping": "edit"}
    seed(*shipment("ОТГ-1", "Упакована", TODAY, project="614К.1"), receiving("В пути", "ЧипДип"),
         kit("REQ.26.0000002", "Новая", item="1"))
    one = count(store, "storekeeper")
    seed(*shipment("ОТГ-2", "Новая", TODAY, project="591К.3"), *shipment("ОТГ-3", "Собрана", TODAY, project="708К.2"),
         *shipment("ОТГ-4", "Новая", TODAY, project="713К.4"), receiving("Принято", "Компэл"), receiving("Карантин", "Ромашка"),
         kit("REQ.26.0000003", "Готов к выдаче", item="2"))
    assert one <= 12
    # Предметы пустой очереди не спрашиваются — поэтому сравнение с базой, где есть все виды дел.
    full = count(store, "storekeeper")
    seed(*shipment("ОТГ-5", "Новая", TODAY, project="591К.4"), *shipment("ОТГ-6", "Собрана", TODAY, project="708К.3"),
         *(receiving(status, f"Поставщик {n}") for n in range(5) for status in ("Принято", "Карантин", "В пути")),
         *(kit(f"REQ.26.00001{n:02}", status, project="901К.1", item=str(n)) for n in range(5) for status in ("Новая",)),
         *(kit(f"REQ.26.00002{n:02}", status, project="902К.1", item=str(n)) for n in range(5) for status in ("Готов к выдаче",)))
    assert count(store, "storekeeper") == full <= 15
    assert count({"myops": "edit"}, "operator") == 0
    admin = count({}, "superadmin")
    kitsets("708К.2", "713К.4")
    assert count({}, "superadmin") == admin


def test_quality_counts_the_handed_boxes_of_the_final_operation(production_api):  # noqa: F811
    from tests.production.test_qc_board_projects import _task
    from tests.production.test_qc_items import _hand

    client, _operator = production_api
    task = _task(client, "706К.6", "КБ1", quantity=4, vswr="none")
    _hand(task, 4)
    _as({"quality": "edit", "production": "view"})
    found = rows(client)
    assert found["qc_boxes"]["count"] == 1
    assert found["qc_boxes"]["extra"] == "4 шт" and found["qc_boxes"]["hint"] == "706К.6 · КБ1"
    assert found["qc_boxes"]["section"] == "quality"


def test_statement_counts_have_an_upper_bound(env):
    """Сколько SQL-запросов делает главная: быстрая часть и отдельная часть «Проекты/Техкарты» — с верхней границей."""
    client, seed, statements = env
    kitsets("708К.2", "713К.4")
    seed(plan("708К.2", TODAY + timedelta(days=2)), *shipment("ОТГ-1", "Упакована", TODAY, project="614К.1"),
         receiving("В пути", "ЧипДип"), kit("REQ.26.0000002", "Новая", item="1"))

    def count(url, permissions, level):
        _as(permissions, level=level)
        statements.clear()
        assert client.get(url).status_code == 200
        return len(statements)

    assert count(URL, {"myops": "edit"}, "operator") == 0
    assert count(f"{URL}/projects", {"myops": "edit"}, "operator") == 0
    assert count(URL, {**STOREKEEPER, "shipping": "edit"}, "storekeeper") <= 12
    assert count(URL, {}, "superadmin") <= 20
    # Дела закупщика — долгое чтение: цифры меню перечитывают быструю часть каждые две минуты, его там нет.
    assert count(URL, {"procurement": "edit"}, "tech_lead") == 0
    # Набор фактов списка «Проекты» читается один раз (карточки проектов — вместе с ним, не вторым `kitsets.list()`).
    projects = count(f"{URL}/projects", {}, "superadmin")
    assert projects <= 44
    assert sum("FROM techcard_kitsets" in text for text in statements) == 1


def _broken(*_args, **_kwargs):
    raise RuntimeError("модуль не ответил")


def test_a_module_that_fails_takes_only_its_own_group(env, monkeypatch):
    client, seed, _statements = env
    kitsets("708К.2")
    seed(receiving("Принято", "ЧипДип"), kit("REQ.26.0000002", "Новая", item="1"))
    monkeypatch.setattr(home_today_api, "_receiving", _broken)
    monkeypatch.setattr(home_today_api, "_shop", _broken)
    _as({}, level="superadmin")
    quick = client.get(URL)
    assert quick.status_code == 200
    assert quick.json()["failed"] == [{"group": "Приёмка", "sections": ["receiving"]}]
    assert {"kit_pick", "ship_out", "qc_boxes", "login_locks"} <= {row["key"] for row in quick.json()["rows"]}
    later = client.get(f"{URL}/projects").json()
    assert later["failed"] == [{"group": "Цех", "sections": ["production"]}]
    assert {"no_deadline", "no_techcard"} <= {row["key"] for row in later["rows"]}


def test_a_healthy_answer_names_no_failed_groups(env):
    client, _seed, _statements = env
    _as({}, level="superadmin")
    assert client.get(URL).json()["failed"] == [] == client.get(f"{URL}/projects").json()["failed"]


def test_a_project_without_a_card_is_named_only_to_who_can_open_projects(env):
    client, _seed, _statements = env
    kitsets("708К.2")
    _as({"techcards": "edit"}, level="tech_lead")
    assert set(rows(client)) == {"etk_draft", "etk_norms"}
    _as({"techcards": "edit", "projects": "view"}, level="tech_lead")
    assert "no_techcard" in rows(client)


def test_the_quick_part_promises_the_project_rows_only_to_their_editors(env):
    client, _seed, _statements = env
    _as({"projects": "edit"}, level="pm")
    body = client.get(URL).json()
    assert body["later"] == ["projects"] and not any(row["group"] in ("Проекты", "Техкарты") for row in body["rows"])
    _as(STOREKEEPER)
    assert client.get(URL).json()["later"] == []
    assert client.get(f"{URL}/projects").json()["rows"] == []


def test_gap_rules_read_only_the_header():
    """`_open_shipments` строит отправку без строк и коробок: правила пробелов обязаны читать только шапку."""
    from app.modules.shipping.domain import Shipment, shipping_gap_codes

    class Untouchable(tuple):
        def __iter__(self):
            raise AssertionError("shipping_gap_codes read the shipment lines")

        def __len__(self):
            raise AssertionError("shipping_gap_codes read the shipment lines")

    header = dict(id=uuid4(), number="ОТГ-1", version=1, created_at=NOW, customer="x", receiver="", shipping_point="",
                  contact="", phone="", terms=None, carrier="", deadline=None, upd_type=None, upd_number="", upd_date=None,
                  upd_url="", pl_number="PL-1", dn_number="", track_number="", packed_at=None, shipped_at=None, manager="",
                  note="")
    from app.modules.shipping.domain import ShipmentStatus
    for status in (ShipmentStatus.NEW, ShipmentStatus.ASSEMBLED, ShipmentStatus.PACKED):
        shipment = Shipment(**header, status=status, lines=Untouchable(), boxes=Untouchable())
        assert shipping_gap_codes(shipment, with_track=False) and shipping_gap_codes(shipment)


def test_kitting_rows_open_the_place_of_the_work(env):
    client, seed, _statements = env
    seed(
        kit("REQ.26.0000002", "Новая", item="1"),
        kit("REQ.26.0000003", "Недоукомплектован", project="708К.2", item="1"),
        kit("REQ.26.0000004", "Готов к выдаче", item="3"),
        kit("REQ.26.0000005", "Укомплектован", item="4"),
    )
    _as({"handout": "edit", "fulfillment": "edit"})
    found = rows(client)
    # Два набора из разных проектов — раздел открывается целиком; две выдачи одного проекта — фильтр по проекту.
    assert found["kit_pick"]["count"] == 2 and found["kit_pick"]["params"] == {}
    assert found["kit_issue"]["count"] == 2 and found["kit_issue"]["params"] == {"q": "614К.1"}
    seed(kit("REQ.26.0000009", "Готов к выдаче", project="708К.2", item="5"))
    _as({"handout": "edit"})
    assert rows(client)["kit_issue"]["params"] == {}


def test_a_single_deed_opens_itself(env):
    client, seed, _statements = env
    seed(kit("REQ.26.0000002", "Новая", item="1"))
    _as({"fulfillment": "edit"})
    assert rows(client)["kit_pick"]["params"] == {"q": "REQ.26.0000002"}


def test_shipment_rows_lead_to_the_data_tab_or_the_shipment(env):
    client, seed, _statements = env
    seed(
        *shipment("ОТГ-1", "Упакована", TODAY, project="614К.1", **{**READY, "upd_number": "", "upd_url": ""}),
        *shipment("ОТГ-3", "Упакована", TODAY + timedelta(days=1), project="708К.2", **READY),
    )
    _as({"shipping_goods": "edit", "shipping": "edit"}, level="storekeeper")
    found = rows(client)
    assert found["ship_data"]["params"]["view"] == "data" and found["ship_data"]["params"]["shipment"]
    assert list(found["ship_out"]["params"]) == ["view", "shipment"] and found["ship_out"]["params"]["view"] == "board"


def test_shipments_of_one_project_filter_by_it(env):
    client, seed, _statements = env
    seed(
        *shipment("ОТГ-1", "Упакована", TODAY, project="614К.1", **{**READY, "upd_number": "", "upd_url": ""}),
        *shipment("ОТГ-5", "Упакована", TODAY, project="614К.1", item="КБ2", **{**READY, "upd_number": "", "upd_url": ""}),
    )
    _as({"shipping": "edit"}, level="storekeeper")
    assert rows(client)["ship_data"]["params"] == {"view": "data", "q": "614К.1"}


def test_draft_cards_open_the_card_or_their_project(env):
    client, seed, _statements = env
    kitsets("708К.2")
    seed(fill(ProjectTechcardRow, project="708К.2", item_index="КБ1", status="Черновик", project_key="708К.2",
              revision=1, version=1, created_at=NOW, updated_at=NOW))
    _as({"techcards": "edit", "projects": "view"}, level="tech_lead")
    assert list(rows(client)["etk_draft"]["params"]) == ["card"]
    seed(fill(ProjectTechcardRow, project="708К.2", item_index="КБ2", status="Черновик", project_key="708К.2",
              revision=1, version=1, created_at=NOW, updated_at=NOW))
    assert rows(client)["etk_draft"]["params"] == {"project": "708К.2"}


def test_issued_cards_with_a_question_about_a_crimp_norm_are_named_to_the_technologist(env):
    """Причину пустой нормы обновление дописывает в выданную карту без ревизии: узнать о ней надо в тот же день (23.12.2026)."""
    client, seed, _statements = env
    kitsets("708К.2", "555К.1")
    missing = "Операция 4 (PRS_X): нет нормы терминала SYM-001T-P0.6 для «Жгут» — сечение провода не определено"
    unconfirmed = "Операция 5 (PRS_X): сечение провода «Жгут» не подтверждено базой — норма терминала T-1 по строке без сечения"
    accepted = "Операция 6 (PRS_X): нет нормы терминала T-2 для 30 AWG"

    def card(project, item, *warnings, status="Выдана", took=(), deadline=None):
        return fill(ProjectTechcardRow, project=project, item_index=item, status=status, project_key=project, revision=1, version=1, deadline=deadline,
                    created_at=NOW, updated_at=NOW, document={"warnings": list(warnings), "accepted_warnings": [{"key": text, "reason": "по образцу"} for text in took]})
    late, soon = TODAY - timedelta(days=1), TODAY + timedelta(days=9)
    seed(card("708К.2", "КБ1", missing, unconfirmed, accepted, "Операция 1 (X): не задана норма времени", took=[accepted], deadline=soon),
         card("708К.2", "КБ2", "Операция 1 (X): не задана норма времени", accepted, took=[accepted]),
         card("555К.1", "КБ1", missing, deadline=late), card("708К.2", "КБ3", missing, status="Черновик"))
    journal(cancelled("555К.1"))
    _as({"techcards": "edit", "projects": "view"}, level="tech_lead")
    row = rows(client)["etk_norms"]
    assert (row["group"], row["label"], row["action"], row["count"], row["hint"]) == ("Техкарты", "Проверить нормы обжима", "Проверить", 1, "708К.2 · КБ1")
    [item] = row["items"]
    assert (item["title"], item["detail"], item["section"]) == ("708К.2 · КБ1", "нет нормы: 1 · сечение провода не подтверждено: 1", "techcards")
    assert list(item["params"]) == list(row["params"]) == ["card"]
    # The deadline the cards are put in order by is shown; the one of a closed project is nobody's.
    assert (row["date"], row["date_label"], row["overdue"]) == (soon.isoformat(), "срок", False) == (item["date"], row["date_label"], item["overdue"])
    assert rows(client)["etk_draft"]["items"][0]["detail"] == "не решено предупреждений: 1"
    seed(card("708К.2", "КБ4", missing), card("708К.2", "КБ5", missing, deadline=late))
    row = rows(client)["etk_norms"]
    assert [(item["title"], item["date"], item["overdue"]) for item in row["items"]] == [
        ("708К.2 · КБ5", late.isoformat(), True), ("708К.2 · КБ1", soon.isoformat(), False), ("708К.2 · КБ4", None, False)]
    assert (row["date"], row["overdue"], row["hint"]) == (late.isoformat(), True, "708К.2 · КБ5, 708К.2 · КБ1, 708К.2 · КБ4")


def test_every_object_opens_itself_and_the_rest_are_counted(env):
    client, seed, _statements = env
    seed(*(kit(f"REQ.26.000000{n}", "Новая", TODAY + timedelta(days=10 - n), item=str(n)) for n in range(1, 6)))
    _as({"fulfillment": "edit"})
    row = rows(client)["kit_pick"]
    # Раньше нужные сверху; кнопка несёт номер и id самой заявки; остальные — «все 5».
    assert [item["title"] for item in row["items"]] == ["614К.1 · КБ5", "614К.1 · КБ4", "614К.1 · КБ3"]
    assert row["more"] == 2 and row["count"] == 5 and row["hint"] == "614К.1 · КБ5, 614К.1 · КБ4, 614К.1 · КБ3 и ещё 2"
    assert row["params"] == {"q": "614К.1"} and row["date"] == (TODAY + timedelta(days=5)).isoformat()
    assert row["items"][0]["params"]["q"] == "REQ.26.0000005" and row["items"][0]["params"]["request"]
    assert row["items"][0]["detail"] == "REQ.26.0000005"


def test_a_delivery_is_taken_from_its_arrival_day_as_one_object(env):
    client, seed, _statements = env
    seed(receiving("В пути", "ЧипДип", TODAY), receiving("В пути", "ЧипДип", TODAY), receiving("В пути", "Компэл"),
         receiving("Карантин", "Ромашка"), receiving("Принято", "Ромашка"))
    _as({"receiving": "edit"})
    found = rows(client)
    [today] = found["receiving_wait"]["items"]
    assert (today["title"], today["detail"], today["date"], today["overdue"]) == ("ЧипДип", "2 позиции", TODAY.isoformat(), False)
    assert today["params"]["chip"] == "В пути" and today["params"]["line"]
    [unknown] = found["receiving_expected"]["items"]
    assert unknown["date"] is None and unknown["detail"] == "1 позиция · день прихода не указан"
    assert found["receiving_quarantine"]["items"][0]["params"]["chip"] == "Карантин"
    assert found["receiving_to_stock"]["items"][0]["params"]["chip"] == "Принято, не разложено"


def test_projects_say_what_is_missing(env):
    client, seed, _statements = env
    kitsets("708К.2")
    seed(fill(ProjectTechcardRow, project="614К.1", item_index="КБ1", status="Черновик", project_key="614К.1",
              revision=1, version=1, created_at=NOW, updated_at=NOW))
    _as({"projects": "edit", "techcards": "edit"}, level="pm")
    found = rows(client)
    assert found["no_deadline"]["items"][0]["detail"] == "без срока с 10.12"
    assert found["no_deadline"]["items"][0]["params"] == {"project": "708К.2"}
    assert found["no_techcard"]["items"][0]["detail"] == "1 КБ без ЭТК"
    assert found["etk_draft"]["items"][0]["detail"] == "ЭТК не собрана"
