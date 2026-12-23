"""«Приёмка с производства» (владелец 14.10.2026): все КБ открытых проектов, что в работе, — от не запущенной до
частично принятой; уехавшее целиком и отменённые / закрытые проекты из списка уходят."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.domain import FinishBasis, ProductionOperation, ProductionStatus, ProductionTask, TaskDelivery
from app.modules.production.infrastructure import (
    SqlAlchemyDeliveryRepository,
    SqlAlchemyOutputRepository,
    SqlAlchemyPlanEventRepository,
    SqlAlchemyPlanProjectRepository,
    SqlAlchemyProductionRepository,
)
from app.modules.production.plan import PlanEvent, PlanProjectSnapshot
from app.modules.production.traceability import ProductionOutput
from app.modules.shipping.domain import FinishedGood, MoveContext
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.shared.clock import shop_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import create_schema
from app.workflows.finished_goods import KbProduction, TaskShare
from app.workflows.production_intake import IntakeFacts, intake_rows, natural_key
from tests.factories import Actor

NOW = datetime(2026, 10, 14, 9, 0)
STOREKEEPER = Actor(id=UUID("10000000-0000-0000-0000-000000000007"), name="Алексей", department="Склад")


def _task(project: str, item: str, quantity: int, *, number: str, site: str = "", status=ProductionStatus.RUNNING) -> ProductionTask:
    operations = tuple(
        ProductionOperation.create(
            position=position, code=f"OP-0{position}", stage="Монтаж", description="", seconds_per_unit=Decimal("60"),
            setup_seconds=Decimal("0"), quantity=quantity,
        ) for position in (1, 2)
    )
    task = ProductionTask.create(
        number=number, source_idempotency_key=f"key:{number}", source_fingerprint="f", project=project, item=item,
        name=f"Жгут {item}", quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        operations=operations, created_at=NOW,
    )
    task = replace(task, handed_to=site, status=status)
    if status is ProductionStatus.DONE:
        # «Выполнено» хранит момент, автора и основание закрытия (CHECK 0239).
        task = replace(task, finished_at=NOW, finished_by="Мастер", finish_basis=FinishBasis.STAGES)
    return task


def _output(task: ProductionTask, position: int, good: int) -> ProductionOutput:
    return ProductionOutput(
        id=uuid4(), session_id=None, task_id=task.id, operation_id=task.operations[position - 1].id, operator_id=uuid4(),
        started_at=NOW, finished_at=NOW, pause_seconds=0, good_quantity=Decimal(good), defect_quantity=Decimal(0),
        output_box_id=uuid4(),
    )


def _kitset(project: str, *runs: tuple[str, int]) -> Kitset:
    return Kitset(
        project=project, customer="Заказчик", calc_source="", updated_at=NOW, updated_by="Технолог", created_at=NOW,
        assemblies=tuple(KitAssembly(index=index, name=f"Жгут {index}", run=Decimal(run)) for index, run in runs),
    )


@pytest.fixture()
def intake_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.shipping_uow_factory = lambda: SqlAlchemyShippingUnitOfWork(sessions)
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=STOREKEEPER, email="sklad@example.test", roles=frozenset({"foreman"}),
        permissions={"shipping_goods": "edit", "warehouse": "edit"},
    )
    app.dependency_overrides[shop_now] = lambda: NOW
    shop = _task("708К.4", "КБ1", 50, number="ПЗ-1")
    site = _task("708К.4", "КБ2", 10, number="ПЗ-2", site="ЖУК")
    done = _task("708К.4", "КБ10", 5, number="ПЗ-3", status=ProductionStatus.DONE)
    gone = _task("708К.4", "КБ3", 20, number="ПЗ-4", status=ProductionStatus.CANCELLED)
    cancelled_project = _task("710К.2", "КБ1", 7, number="ПЗ-5", status=ProductionStatus.DONE)
    with sessions() as session:
        SqlAlchemyPlanProjectRepository(session).replace((
            PlanProjectSnapshot(imported_at=NOW, project="708К.4", customer="Заказчик А", deadline=date(2026, 11, 1)),
            PlanProjectSnapshot(imported_at=NOW, project="709К.1", customer="Заказчик Б"),
            PlanProjectSnapshot(imported_at=NOW, project="710К.2", customer="Заказчик В", deadline=date(2026, 10, 1)),
            PlanProjectSnapshot(imported_at=NOW, project="711К.3", customer="Заказчик Г", status="Закрыт"),
            PlanProjectSnapshot(imported_at=NOW, project="712К.1", customer="Заказчик Д", deadline=date(2026, 10, 20)),
        ))
        SqlAlchemyPlanEventRepository(session).add(PlanEvent(
            project="710К.2", occurred_at=NOW, who="Руководитель", kind="Статус проекта", value="Отменён",
        ))
        kitsets = SqlAlchemyKitsetRepository(session)
        kitsets.save(_kitset("708К.4", ("КБ1", 50), ("КБ2", 10), ("КБ3", 20), ("КБ10", 5), ("КБ4", 6)))
        kitsets.save(_kitset("709К.1", ("КБ1", 3)))
        kitsets.save(_kitset("710К.2", ("КБ1", 7)))
        kitsets.save(_kitset("711К.3", ("КБ1", 2)))
        kitsets.save(_kitset("712К.1", ("КБ2", 4)))
        tasks = SqlAlchemyProductionRepository(session)
        for task in (shop, site, done, gone, cancelled_project):
            tasks.add(task)
        outputs = SqlAlchemyOutputRepository(session)
        outputs.add(_output(shop, 1, 50))  # первая операция — не изделие
        outputs.add(_output(shop, 2, 30))
        SqlAlchemyDeliveryRepository(session).save(TaskDelivery(uuid4(), site.id, "ЖУК", 4, NOW, "Мастер ЖУК"))
        session.commit()
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        uow.goods.add(FinishedGood.create(
            project="708К.4", item_index="КБ1", customer="Заказчик", article="", name="Жгут КБ1 изделие",
            ordered=Decimal(50), unit="шт",
        ))
        uow.goods.add(FinishedGood.create(
            project="708К.4", item_index="КБ4", customer="Заказчик", article="", name="Жгут КБ4", ordered=Decimal(6), unit="шт",
        ))
        uow.commit()
    client = TestClient(app)
    # КБ4 сделана до ERP (заданий нет): принята до тиража и уехала целиком.
    assert client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": "k-4"}, json={
        "lines": [{"project": "708К.4", "item_index": "КБ4", "quantity": "6", "confirm_beyond_tasks": True}],
    }).status_code == 200
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Администратор", department="ERP"), email="a@example.test", roles=frozenset({"admin"}), permissions={},
    )
    good = next(item for item in client.get("/api/shipping/goods").json()["goods"] if item["item_index"] == "КБ4")
    allowed = client.post("/api/shipping/project-pack-permissions", json={
        "project": "708К.4", "lines": [{"item_index": "КБ4", "quantity": "6", "version": 0}],
    })
    assert allowed.status_code == 200, allowed.text
    shipment = client.post("/api/shipping/shipments", json={
        "receiver": "Получатель", "shipping_point": "Москва", "phone": "+7 900 000-00-00", "terms": "САМОВЫВОЗ", "upd_type": "ЭДО", "upd_number": "1",
        "lines": [{"good_id": good["id"], "quantity": "6"}],
    }).json()["shipment"]
    assert client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={"version": shipment["version"]}).status_code == 200
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=STOREKEEPER, email="sklad@example.test", roles=frozenset({"foreman"}),
        permissions={"shipping_goods": "edit", "warehouse": "edit"},
    )
    yield client, engine
    app.dependency_overrides.pop(authenticated_principal, None)
    app.dependency_overrides.pop(shop_now, None)
    del app.state.shipping_uow_factory
    engine.dispose()


def _rows(client) -> list[dict]:
    response = client.get("/api/shipping/intake")
    assert response.status_code == 200, response.text
    return response.json()["rows"]


def test_intake_lists_every_kb_of_open_projects_until_everything_is_sent(intake_api):
    client, _ = intake_api
    accepted = client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": "k-1"}, json={
        "lines": [{"project": "708К.4", "item_index": "КБ1", "quantity": "12"}],
    })
    assert accepted.status_code == 200, accepted.text
    rows = _rows(client)
    # По сроку (без срока — в конце), КБ по номеру: КБ2 раньше КБ10; отменённый 710К.2 и закрытый 711К.3 не видны,
    # КБ4 уехала целиком.
    assert [(row["project"], row["item_index"]) for row in rows] == [
        ("712К.1", "КБ2"),
        ("708К.4", "КБ1"), ("708К.4", "КБ2"), ("708К.4", "КБ3"), ("708К.4", "КБ10"),
        ("709К.1", "КБ1"),
    ]
    by_kb = {(row["project"], row["item_index"]): row for row in rows}

    partly_accepted = by_kb[("708К.4", "КБ1")]
    assert partly_accepted["good_id"] and partly_accepted["good_version"] == 2 and partly_accepted["grn"]
    assert {key: partly_accepted[key] for key in (
        "customer", "deadline", "name", "unit", "stage", "needed", "launched", "delivered", "accepted", "packed", "sent",
        "remaining", "location",
    )} == {
        "customer": "Заказчик А", "deadline": "2026-11-01", "name": "Жгут КБ1 изделие", "unit": "шт", "stage": "В работе",
        "needed": "50", "launched": "50", "delivered": "30", "accepted": "12", "packed": "0", "sent": "0",
        "remaining": "38", "location": "",  # в работе — до заказанного (владелец 28.10.2026), не до сданного цехом
    }
    assert partly_accepted["tasks"] == [{"number": "ПЗ-1", "status": "Запущено", "site": "", "quantity": 50, "delivered": "30"}]

    assert [(act["quantity"], act["taken"], act["shipped"]) for act in partly_accepted["acts"]] == [("12", "0", "0")]

    partly_handed = by_kb[("708К.4", "КБ2")]
    assert (partly_handed["needed"], partly_handed["launched"], partly_handed["delivered"], partly_handed["remaining"]) == (
        "10", "10", "4", "10",
    )
    assert partly_handed["good_id"] is None and partly_handed["good_version"] is None and partly_handed["grn"] is None
    assert partly_handed["tasks"][0]["site"] == "ЖУК"

    not_launched = by_kb[("708К.4", "КБ3")]  # единственное задание отменено — как не запущенная
    assert (not_launched["stage"], not_launched["needed"], not_launched["launched"], not_launched["delivered"],
            not_launched["remaining"], not_launched["tasks"]) == ("Новый", "20", "0", "0", "0", [])
    assert by_kb[("709К.1", "КБ1")]["deadline"] is None and by_kb[("709К.1", "КБ1")]["needed"] == "3"

    done = by_kb[("708К.4", "КБ10")]
    # Задание «Выполнено», коробок у ОТК нет — производство закончено: «Готово» (владелец 29.10).
    assert (done["stage"], done["delivered"], done["remaining"]) == ("Готово", "5", "5")
    # Permission for the shipped KB4 must not authorize other KBs of the same project.
    assert partly_accepted["pack_allowed"] is False and partly_handed["pack_allowed"] is False
    assert by_kb[("709К.1", "КБ1")]["pack_allowed"] is False
    # `pack_decided` — устаревший синоним `pack_allowed` на один выпуск (старый фронтенд).
    assert all(row["pack_decided"] is row["pack_allowed"] for row in rows)
    assert all(row["pack_allowed"] is (Decimal(row["pack_permission_remaining"]) > 0) for row in rows)

    for row in rows:  # в работе — до заказанного (или сданного, если сдано больше); не запущена — до сданного
        in_work = row["tasks"] or row["stage"] in (
            "Распланировано", "В работе", "Готово", "ОТК", "ОТК пройден", "Готово к отгрузке", "На отгрузке",
        )
        cap = max(Decimal(row["needed"]), Decimal(row["delivered"])) if in_work else Decimal(row["delivered"])
        assert Decimal(row["remaining"]) == max(cap - Decimal(row["accepted"]), Decimal(0))


def test_intake_reads_in_bulk_not_per_kb(intake_api):
    client, engine = intake_api
    statements: list[str] = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        _rows(client)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    # Ни запроса ГП, набора или карточки ТК на КБ: по одному на всё.
    assert sum("FROM finished_goods " in sql for sql in statements) == 1
    assert sum("FROM finished_goods_acts" in sql for sql in statements) == 1
    assert sum("FROM techcard_kitsets" in sql for sql in statements) == 1
    assert len(statements) < 60


def test_intake_answers_with_picked_kit_requests_closed_remainder_included(intake_api):
    """Набранная заявка на комплект (и заявка с закрытым остатком) читается колонками: экран не падает (прод 10.12:
    500 на каждой открытой «Приёмке с производства», пока есть хоть одна набранная заявка)."""
    client, engine = intake_api
    with Session(engine) as session:
        session.add(FulfillmentRequestRow(
            id=uuid4(), number="REQ.26.0900", source_idempotency_key="intake-kit", source_fingerprint="f" * 64,
            version=1, created_at=NOW, requester="Инженер", purpose="708К.4 КБ2", deadline=None,
            status=FulfillmentStatus.COMPLETE.value, handout_location=None, return_location=None,
        ))
        session.add(FulfillmentRequestRow(
            id=uuid4(), number="REQ.26.0901", source_idempotency_key="intake-kit-short", source_fingerprint="e" * 64,
            version=1, created_at=NOW, requester="Инженер", purpose="708К.4 КБ3", deadline=None,
            status=FulfillmentStatus.DONE.value, handout_location=None, return_location=None,
            kb_quantity=5, pieces_issued=5, remainder_closed_kb=20, remainder_closed_by="Кладовщик",
            remainder_closed_at=NOW, remainder_closed_reason="нет материала",
        ))
        session.commit()
    rows = {row["item_index"]: row for row in _rows(client) if row["project"] == "708К.4"}
    assert {"КБ2", "КБ3"} <= set(rows)


def test_intake_needs_shipping_view(intake_api):
    client, _ = intake_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Менеджер", department="Продажи"), email="pm@example.test", roles=frozenset({"commercial"}),
        permissions={"shipping": "view"},
    )
    assert client.get("/api/shipping/intake").status_code == 200
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(name="Оператор", department="Цех"), email="op@example.test", roles=frozenset({"operator"}),
        permissions={"warehouse": "edit", "production": "edit"},
    )
    assert client.get("/api/shipping/intake").status_code == 403


def _good(item: str, ordered: int, *, accepted: int = 0, sent: int = 0) -> FinishedGood:
    good = FinishedGood.create(
        project="720К.1", item_index=item, customer="", article="", name=f"Жгут {item}", ordered=Decimal(ordered), unit="шт",
    )
    return replace(good, accepted=Decimal(accepted), shipped=Decimal(sent), sent=Decimal(sent))


@pytest.mark.parametrize("second_accepted", [0, 4, 5])
def test_auto_packing_checks_every_order_kb_before_filtering_rows(second_accepted):
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="720К.1"),),
        kitsets=(_kitset("720К.1", ("КБ1", 10), ("КБ2", 5)),),
        goods=(_good("КБ1", 10, accepted=10, sent=3), _good("КБ2", 5, accepted=second_accepted)),
    )
    rows = {row.item_index: row for row in intake_rows(facts)}
    first = rows["КБ1"]
    assert first.pack_auto_allowed is (second_accepted == 5)
    assert first.pack_permission_remaining == (7 if second_accepted == 5 else 0)
    assert first.pack_permission_quantity == (10 if second_accepted == 5 else 3)


def test_already_sent_kb_counts_toward_whole_order_acceptance():
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="720К.1"),),
        kitsets=(_kitset("720К.1", ("КБ1", 10), ("КБ2", 5)),),
        goods=(_good("КБ1", 10, accepted=10), _good("КБ2", 5, accepted=5, sent=5)),
    )
    [row] = intake_rows(facts)
    assert row.item_index == "КБ1" and row.pack_auto_allowed
    assert row.pack_permission_remaining == 10


def test_remaining_is_up_to_the_order_for_a_kb_in_work_even_when_the_shop_delivered_less():
    kb = KbProduction(
        key="720К.1|КБ1", project="720К.1", item_index="КБ1", name="Жгут", run=Decimal(10), delivered=Decimal(4),
        tasks=(TaskShare("ПЗ-1", "Запущено", "", 10, Decimal(4)),),
    )
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="720К.1"),),
        goods=(_good("КБ1", 10, accepted=6), _good("КБ2", 3, sent=2), _good("КБ3", 3, accepted=3, sent=3)),
        production={kb.key: kb},
    )
    rows = {row.item_index: row for row in intake_rows(facts)}
    # Владелец 28.10.2026: «всё, что в работе, можно принять» — до тиража, хоть по заданиям цех сдал меньше (4 < 6 принятых).
    assert rows["КБ1"].remaining == 4 and rows["КБ1"].launched == 10
    assert rows["КБ2"].sent == 2 and rows["КБ2"].remaining == 0  # уехало 2 из 3 — ещё в списке
    assert "КБ3" not in rows  # уехало всё


def test_surplus_already_lotted_is_not_offered_again():
    kb = KbProduction(
        key="720К.1|КБ1", project="720К.1", item_index="КБ1", name="Жгут", run=Decimal(10), delivered=Decimal(12),
        tasks=(TaskShare("ПЗ-1", "Выполнено", "", 10, Decimal(12)),),
    )
    good = _good("КБ1", 10, accepted=10)
    facts = IntakeFacts(projects=(PlanProjectSnapshot(project="720К.1"),), goods=(good,), production={kb.key: kb})
    assert intake_rows(facts)[0].remaining == 2  # цех сдал 12, в КБ принято 10
    # Излишек 2 уже принят партией запаса (0232): те же штуки второй раз не предлагаются.
    [row] = intake_rows(replace(facts, surplus={good.id: Decimal(2)}))
    assert (row.surplus, row.remaining) == (Decimal(2), 0)


def test_pieces_transferred_from_stock_are_not_counted_as_taken_from_the_shop():
    kb = KbProduction(
        key="720К.1|КБ1", project="720К.1", item_index="КБ1", name="Жгут", run=Decimal(10), delivered=Decimal(10),
        tasks=(TaskShare("ПЗ-1", "Выполнено", "", 10, Decimal(10)),),
    )
    # Принято 10: 6 от цеха и 4 из запаса без заказа (0233) — цех сдал 10, принять можно ещё 4 (они уйдут излишком).
    good = replace(_good("КБ1", 10, accepted=10), transferred=Decimal(4))
    facts = IntakeFacts(projects=(PlanProjectSnapshot(project="720К.1"),), goods=(good,), production={kb.key: kb})
    assert intake_rows(facts)[0].remaining == 4


def test_kb_without_a_known_run_stays_and_natural_order():
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="721К.1"),),
        kitsets=(_kitset("721К.1", ("КБ10", 0), ("КБ2", 1), ("КБ1", 1)),),
    )
    assert [(row.item_index, row.needed) for row in intake_rows(facts)] == [
        ("КБ1", 1), ("КБ2", 1), ("КБ10", 0),
    ]
    assert natural_key("КБ2") < natural_key("КБ10") < natural_key("КБ10А")


def test_kb_marked_shipped_leaves_the_intake_even_without_erp_shipments():
    """Владелец 14.10: КБ с этапом «Отгружено» (отгружено ещё в Google, отмечено вручную) — принимать нечего."""
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="722К.1"),),
        kitsets=(_kitset("722К.1", ("КБ1", 5), ("КБ2", 5)),),
        events=(PlanEvent(project="722К.1", item_index="КБ2", occurred_at=NOW, who="Мастер", kind="Этап КБ", value="Отгружено"),),
    )
    assert [row.item_index for row in intake_rows(facts)] == ["КБ1"]


def test_kb_in_work_without_erp_tasks_can_be_accepted_up_to_the_order():
    """Владелец 14.10: цех ведёт КБ вне заданий ERP — «В работе» без заданий принимается до заказанного минус принятое,
    «Новый» — нет (как предел `finished_goods._limit` без заданий: заказанное)."""
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="723К.1"),),
        kitsets=(_kitset("723К.1", ("КБ1", 50), ("КБ2", 50)),),
        goods=(replace(_good("КБ1", 50, accepted=20), project="723К.1"), replace(_good("КБ2", 50), project="723К.1")),
        events=(PlanEvent(project="723К.1", item_index="КБ1", occurred_at=NOW, who="Мастер", kind="Этап КБ", value="В работе"),),
    )
    rows = {row.item_index: row for row in intake_rows(facts)}
    assert (rows["КБ1"].stage, rows["КБ1"].remaining) == ("В работе", 30)
    assert rows["КБ2"].remaining == 0


@pytest.mark.parametrize("stage", ["Готово", "ОТК", "ОТК пройден"])
def test_kb_ready_or_at_qc_without_erp_tasks_can_be_accepted_up_to_the_order(stage):
    """Владелец 29.10: «Готово», «ОТК» и «ОТК пройден» — сделано, ждёт приёмки: принимается до заказанного."""
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="723К.1"),),
        kitsets=(_kitset("723К.1", ("КБ1", 50)),),
        goods=(replace(_good("КБ1", 50, accepted=20), project="723К.1"),),
        events=(PlanEvent(project="723К.1", item_index="КБ1", occurred_at=NOW, who="Мастер", kind="Этап КБ", value=stage),),
    )
    [row] = intake_rows(facts)
    assert (row.stage, row.remaining) == (stage, 30)


def test_intake_rows_carry_acceptance_acts_and_a_rollback_shrinks_the_latest(intake_api):
    client, engine = intake_api
    for key, quantity in (("k-a1", "12"), ("k-a2", "8")):
        assert client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": key}, json={
            "lines": [{"project": "708К.4", "item_index": "КБ1", "quantity": quantity, "location": "Ячейка 3"}],
        }).status_code == 200
    kb1 = next(row for row in _rows(client) if (row["project"], row["item_index"]) == ("708К.4", "КБ1"))
    assert [(act["quantity"], act["location"]) for act in kb1["acts"]] == [("12", "Ячейка 3"), ("8", "Ячейка 3")]
    assert len({act["grn"] for act in kb1["acts"]}) == 2 and kb1["acts"][0]["grn"] == kb1["grn"]
    assert kb1["acts"][0]["received_at"] and kb1["accepted"] == "20" and kb1["remaining"] == "30"  # до заказанного 50 (28.10)
    # Откат руководителя «принято → в производство» на 5 шт сначала укорачивает последний акт.
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    with SqlAlchemyShippingUnitOfWork(sessions) as uow:
        current = next(good for good in uow.goods.list(limit=100) if good.item_index == "КБ1")
        uow.goods.add(replace(current, accepted=current.accepted - 5, version=current.version + 1), MoveContext(
            actor="Руководитель", occurred_at=NOW + timedelta(minutes=5), reason="пересорт", correction=True,
        ))
        uow.commit()
    rows = _rows(client)
    kb1 = next(row for row in rows if (row["project"], row["item_index"]) == ("708К.4", "КБ1"))
    assert [act["quantity"] for act in kb1["acts"]] == ["12", "3"] and kb1["accepted"] == "15"
    assert next(row for row in rows if (row["project"], row["item_index"]) == ("708К.4", "КБ2"))["acts"] == []


def _stage_mark(project: str, item: str, stage: str) -> PlanEvent:
    return PlanEvent(project=project, item_index=item, occurred_at=NOW, who="Мастер", kind="Этап КБ", value=stage)


def test_rows_carry_the_lowest_stage_of_the_project():
    """Этап проекта = низший этап по всем КБ: у обеих строк «В работе», пока КБ2 не дошла дальше."""
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="724К.1"),),
        kitsets=(_kitset("724К.1", ("КБ1", 5), ("КБ2", 5)),),
        events=(_stage_mark("724К.1", "КБ1", "Принято складом"), _stage_mark("724К.1", "КБ2", "В работе")),
    )
    rows = {row.item_index: row for row in intake_rows(facts)}
    assert (rows["КБ1"].stage, rows["КБ2"].stage) == ("Принято складом", "В работе")
    assert (rows["КБ1"].project_stage, rows["КБ2"].project_stage) == ("В работе", "В работе")


def test_project_stage_counts_a_shipped_kb_that_left_the_rows():
    facts = IntakeFacts(
        projects=(PlanProjectSnapshot(project="725К.1"),),
        kitsets=(_kitset("725К.1", ("КБ1", 5), ("КБ2", 5)),),
        events=(_stage_mark("725К.1", "КБ1", "Отгружено"), _stage_mark("725К.1", "КБ2", "ОТК")),
    )
    rows = intake_rows(facts)
    assert [(row.item_index, row.project_stage) for row in rows] == [("КБ2", "ОТК")]


def test_acts_report_what_is_taken_into_shipments_and_what_is_already_shipped(intake_api):
    """КБ4 уехала целиком: её акт — 6 штук взято и 6 отгружено (откат такого акта невозможен); по другим актам 0."""
    from sqlalchemy import select
    from app.modules.shipping.infrastructure import ShipmentLineLotRow, SqlAlchemyShipmentRepository
    _, engine = intake_api
    with Session(engine) as session:
        ids = list(session.scalars(select(ShipmentLineLotRow.act_id).where(ShipmentLineLotRow.act_id.is_not(None))))
        assert ids, "the fixture ships КБ4 from its act"
        repository = SqlAlchemyShipmentRepository(session)
        assert repository.shipped_from_acts(ids) == repository.taken_from_acts(ids)
        assert sum(repository.shipped_from_acts(ids).values()) == Decimal(6)


# ── Что ОТК сказал про КБ (`goods_qc`) ──────────────────────────────────────────────────────────────────────────────


INSPECTOR = UUID("10000000-0000-0000-0000-000000000009")


def _pieces(session: Session, task: ProductionTask, *pieces: tuple) -> None:
    """Изделия задания: (статус, лежит в коробке, попытки ОТК по порядку — (решение, распоряжение))."""
    from app.modules.production.infrastructure import ProductionBoxRow, ProductionQcReviewRow, ProductionSerialRow
    from app.modules.production.traceability import BoxStatus

    box_id = None
    if any(in_box for _status, in_box, _reviews in pieces):
        box_id = uuid4()
        session.add(ProductionBoxRow(
            id=box_id, version=1, task_id=task.id, operation_id=task.operations[-1].id, operation_position=2, item=task.item,
            operator_id=INSPECTOR, quantity=Decimal(len(pieces)), consumed=Decimal(0), reserved=Decimal(0),
            status=BoxStatus.CONFIRMED.value, created_at=NOW, return_reason="",
        ))
        session.flush()
    for position, (status, in_box, reviews) in enumerate(pieces, start=1):
        serial = ProductionSerialRow(
            id=uuid4(), serial_number=f"{task.number}-{position:04d}", task_id=task.id, position=position, status=status,
            current_box_id=box_id if in_box else None,
        )
        session.add(serial)
        session.flush()
        for attempt, (state, disposition) in enumerate(reviews, start=1):
            decided = state != "open"
            defect = f"Б-{task.number}-{position}-{attempt}"[:20] if state == "rejected" else None
            session.add(ProductionQcReviewRow(
                id=uuid4(), serial_id=serial.id, attempt=attempt, state=state, version=1, opened_at=NOW,
                inspector_id=INSPECTOR if decided else None, inspector_name="Контролёр" if decided else "",
                decided_at=NOW if decided else None, reason="отрыв" if state == "rework" else "",
                defect_number=defect, defect_character="Обжим" if defect else "", defect_description="отрыв" if defect else "",
                disposition=disposition, disposed_by="Мастер" if disposition else "", disposed_at=NOW if disposition else None,
                act_reference="акт 1" if disposition else "",
            ))


def _otk(client, item: str) -> dict | None:
    return next(row for row in _rows(client) if (row["project"], row["item_index"]) == ("708К.4", item))["otk"]


def _seed_pieces(engine, number: str, *pieces: tuple) -> None:
    from app.modules.production.infrastructure import ProductionTaskRow
    with Session(engine) as session:
        repository = SqlAlchemyProductionRepository(session)
        task_id = session.query(ProductionTaskRow.id).filter(ProductionTaskRow.number == number).scalar()
        _pieces(session, repository.get(task_id), *pieces)
        session.commit()


def _facts(accepted=0, rework=0, rejected=0, undecided=0, cancelled=0, excess="0", outside="0") -> dict:
    return {"accepted": accepted, "rework": rework, "rejected": rejected, "undecided": undecided, "cancelled": cancelled,
            "excess": excess, "outside": outside}


@pytest.mark.parametrize(("piece", "expected"), [
    # Решения нет: в работе, на проверке; «Сдано на ГП» без коробки — склад принял сам, ОТК не решал.
    (("В работе", False, ()), "undecided"),
    (("В работе", False, (("open", None),)), "undecided"),
    (("Сдано на ГП", False, ()), "undecided"),
    # Принято: статусом, коробкой, решением по изделию до приёмки коробки.
    (("Принято ОТК", True, ()), "accepted"),
    (("Сдано на ГП", True, ()), "accepted"),
    (("В работе", False, (("accepted", None),)), "accepted"),
    (("Сдано на ГП", False, (("accepted", None),)), "accepted"),
    # Брак: ждёт решения, списан, брак коробки без решения по изделию.
    (("Брак", False, (("rejected", None),)), "rejected"),
    (("Брак", True, (("rejected", "Списание"),)), "rejected"),
    (("Брак", True, ()), "rejected"),
    # «Использовать как есть» — принято, и пока коробка не принята, и у старых строк со статусом «Брак».
    (("В работе", False, (("rejected", "Использовать как есть"),)), "accepted"),
    (("Брак", False, (("rejected", "Использовать как есть"),)), "accepted"),
    # «Доработка» — на доработке, а не брак; сдано после неё — ждёт нового решения; решает последняя попытка.
    (("На доработке", False, (("rejected", "Доработка"),)), "rework"),
    (("На доработке", False, (("rework", None),)), "rework"),
    (("На доработке", False, ()), "rework"),
    (("В работе", False, (("rejected", "Доработка"), ("open", None))), "undecided"),
    (("В работе", False, (("accepted", None), ("open", None))), "undecided"),
    (("В работе", False, (("rework", None), ("accepted", None))), "accepted"),
    # Прежнее «годен» не перекрывает статус изделия.
    (("Брак", False, (("accepted", None),)), "rejected"),
    (("На доработке", False, (("accepted", None),)), "rework"),
])
def test_intake_says_what_otk_decided_about_a_piece(intake_api, piece, expected):
    client, engine = intake_api
    _seed_pieces(engine, "ПЗ-1", piece)
    assert _otk(client, "КБ1") == _facts(**{expected: 1})


def test_kb_without_pieces_in_the_erp_has_no_otk_facts(intake_api):
    client, _ = intake_api
    assert all(row["otk"] is None for row in _rows(client))


def test_pieces_of_a_cancelled_task_do_not_count(intake_api):
    client, engine = intake_api
    _seed_pieces(engine, "ПЗ-4", ("Брак", False, ()), ("Принято ОТК", True, ()))
    assert _otk(client, "КБ3") is None


def test_facts_of_one_kb_are_summed_over_its_tasks_and_spellings(intake_api):
    client, engine = intake_api
    with Session(engine) as session:
        SqlAlchemyProductionRepository(session).add(_task(" 708к.4 ", " кб1 ", 5, number="ПЗ-8"))
        session.commit()
    _seed_pieces(engine, "ПЗ-1", ("Принято ОТК", True, ()), ("Брак", True, ()))
    _seed_pieces(engine, "ПЗ-8", ("Принято ОТК", True, ()), ("В работе", False, ()))
    assert _otk(client, "КБ1") == _facts(accepted=2, rejected=1, undecided=1)
    assert _otk(client, "КБ2") is None


def test_accepted_beyond_the_good_pieces_is_marked_and_nothing_is_refused(intake_api):
    """ПЗ-3: тираж 5, один брак и одна доработка — годных не больше трёх. Три принятых ничего не доказывают, четвёртое —
    да; приёмка при этом проходит как раньше, без отказа и вопроса."""
    client, engine = intake_api
    _seed_pieces(engine, "ПЗ-3", *[("Принято ОТК", True, ())] * 2, ("В работе", False, ()), ("Брак", True, ()), ("На доработке", False, ()))
    counts = {"accepted": 2, "rework": 1, "rejected": 1, "undecided": 1}

    def accept(key: str, quantity: str):
        answer = client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": key}, json={
            "lines": [{"project": "708К.4", "item_index": "КБ10", "quantity": quantity}],
        })
        assert answer.status_code == 200, answer.text

    accept("k-q1", "3")
    assert _otk(client, "КБ10") == _facts(**counts)
    accept("k-q2", "1")
    assert _otk(client, "КБ10") == _facts(**counts, excess="1")


@pytest.mark.parametrize(("facts", "taken", "made", "excess", "outside"), [
    ({"accepted": 9, "rejected": 1}, 9, 10, 0, 0),
    ({"accepted": 9, "rejected": 1}, 10, 10, 1, 0),
    ({"accepted": 5, "rework": 3, "rejected": 2}, 8, 10, 3, 0),
    ({"undecided": 10}, 10, 10, 0, 0),                          # решения нет — не брак
    ({"rejected": 1}, 0, 1, 0, 0),
    # Принято больше, чем изделий с номерами: часть сделана мимо заданий, брак на складе не доказан — называем её штуки.
    ({"accepted": 9, "rejected": 1}, 11, 10, 0, 1),
    ({"accepted": 7, "rework": 1}, 20, 8, 0, 12),
    ({"accepted": 10}, 12, 10, 0, 2),
    # Задание есть, а номеров у его штук нет: ни брак, ни «вне заданий» не доказаны.
    ({"accepted": 4, "rejected": 1}, 8, 10, 0, 0),
    ({"accepted": 4, "rejected": 1}, 5, 10, 0, 0),
    ({"accepted": 9, "rejected": 1}, 10, 12, 0, 0),             # цех сдал сверх тиража: годных хватает
    ({"accepted": 9, "rejected": 1}, 12, 12, 0, 0),
    ({"accepted": 11, "rejected": 1}, 10, 10, 0, 0),            # изделий больше тиража: годных 11
])
def test_defects_are_named_only_when_numbered_pieces_prove_them(facts, taken, made, excess, outside):
    from app.workflows.goods_qc import OtkFacts
    value = OtkFacts(**facts)
    assert (value.excess(Decimal(taken), Decimal(made)), value.outside(Decimal(taken), Decimal(made))) == (excess, outside)


def test_kb_partly_made_outside_erp_tasks_stays_neutral(intake_api):
    """КБ1: заказ 50, номера только у 50 штук задания, одна — брак. Принято 50 — брак точно на складе; ещё 3 сделаны мимо
    заданий — уже не доказано: строка нейтральна и называет их."""
    from app.modules.shipping.infrastructure import FinishedGoodRow
    client, engine = intake_api
    _seed_pieces(engine, "ПЗ-1", *[("Принято ОТК", True, ())] * 49, ("Брак", True, ()))

    def accepted(ordered: int, quantity: str, key: str) -> dict:
        with Session(engine) as session:
            session.query(FinishedGoodRow).filter_by(project="708К.4", item_index="КБ1").update({"ordered": Decimal(ordered)})
            session.commit()
        answer = client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": key}, json={
            "lines": [{"project": "708К.4", "item_index": "КБ1", "quantity": quantity, "confirm_beyond_tasks": True}]})
        assert answer.status_code == 200, answer.text
        return _otk(client, "КБ1")

    assert accepted(50, "50", "k-o1") == _facts(accepted=49, rejected=1, excess="1")
    assert accepted(53, "3", "k-o2") == _facts(accepted=49, rejected=1, outside="3")


def test_pieces_shipped_before_erp_are_not_counted_against_erp_pieces():
    """Заказ 100, до ERP уехало 30, в ERP задания на 70 штук, 5 — брак; склад принял 40 из 65 годных: принято всего 70, но
    брак на складе не доказан."""
    from app.workflows.goods_qc import OtkFacts
    kb = KbProduction(
        key="720К.1|КБ1", project="720К.1", item_index="КБ1", name="Жгут", run=Decimal(70), delivered=Decimal(70),
        tasks=(TaskShare("ПЗ-1", "Выполнено", "", 70, Decimal(70)),),
    )
    good = _good("КБ1", 100).ship_before_erp(Decimal(30))

    def row(accepted_in_erp: int):
        [result] = intake_rows(IntakeFacts(
            projects=(PlanProjectSnapshot(project="720К.1"),), production={kb.key: kb},
            goods=(replace(good, accepted=good.accepted + accepted_in_erp),),
            otk={kb.key: OtkFacts(accepted=65, rejected=5)}))
        return result

    first = row(40)
    assert (first.accepted, first.otk_excess, first.otk_outside) == (70, 0, 0)
    assert first.remaining == 30  # предел приёмки прежний: заказ 100 − принято 70
    assert (row(65).otk_excess, row(66).otk_excess, row(70).otk_excess) == (0, 1, 5)
    assert (row(71).otk_excess, row(71).otk_outside) == (0, 1)


def test_pieces_converted_from_a_mistaken_receipt_are_outside_erp_tasks(intake_api):
    """КБ1: заказ 50, в задании 50 изделий, одно — брак. От цеха принято 40, ещё 10 переведены из партии склада: всего 50, но
    брак на складе не доказан. Перевод отменили и приняли 10 от цеха — доказан."""
    from app.modules.warehouse.domain import StockLot
    from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
    from app.workflows.misreceipt_to_finished import ConvertCommand, SourceLot, UndoCommand, convert, undo
    client, engine = intake_api
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    _seed_pieces(engine, "ПЗ-1", *[("Принято ОТК", True, ())] * 49, ("Брак", True, ()))
    lot = StockLot.create(
        warehouse="ЦАР", grn="PPM.26.000148", package="", name="Жгут КБ1", item_type="Прочее", purpose="Склад", unit="шт",
        quantity=Decimal(10), storage_location="", source_receiving_ids=("receipt",), location_as_is=True,
        article="ЖГ-1", series="0921039", manufacturer="")
    with SqlAlchemyWarehouseUnitOfWork(sessions) as uow:
        uow.warehouse.add(lot)
        uow.commit()

    def accept(key: str, quantity: str) -> None:
        answer = client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": key}, json={
            "lines": [{"project": "708К.4", "item_index": "КБ1", "quantity": quantity, "confirm_beyond_tasks": True}]})
        assert answer.status_code == 200, answer.text

    accept("k-m1", "40")
    good = next(row for row in _rows(client) if (row["project"], row["item_index"]) == ("708К.4", "КБ1"))
    moved = convert(ConvertCommand(
        idempotency_key="move-1", good_id=UUID(good["good_id"]), good_version=good["good_version"],
        lots=(SourceLot(lot.id, lot.version, Decimal(10)),), note="", actor=STOREKEEPER, now=NOW + timedelta(minutes=1)), sessions)
    row = next(row for row in _rows(client) if (row["project"], row["item_index"]) == ("708К.4", "КБ1"))
    assert row["accepted"] == "50" and row["otk"] == _facts(accepted=49, rejected=1, outside="10")
    assert [act.get("sources") for act in row["acts"]] == [
        None, [{"grn": "PPM.26.000148", "series": "0921039", "quantity": "10"}]]

    undo(UndoCommand(moved.id, moved.version, "ошиблись партией", STOREKEEPER, NOW + timedelta(minutes=2)), sessions)
    assert _otk(client, "КБ1") == _facts(accepted=49, rejected=1)
    accept("k-m2", "10")
    assert _otk(client, "КБ1") == _facts(accepted=49, rejected=1, excess="1")


def test_pieces_of_a_cancelled_task_make_the_line_neutral(intake_api):
    """5 годных приняты из отменённого задания, новое — на 5 с одним браком: принято 5, счёт по новому заданию «доказал»
    бы брак. Изделия отменённого названы, строка нейтральна."""
    client, engine = intake_api
    with Session(engine) as session:
        SqlAlchemyProductionRepository(session).add(_task("708К.4", "КБ10", 5, number="ПЗ-9", status=ProductionStatus.CANCELLED))
        session.commit()
    _seed_pieces(engine, "ПЗ-3", *[("Принято ОТК", True, ())] * 4, ("Брак", True, ()))
    assert client.post("/api/shipping/finished-goods/accept", headers={"Idempotency-Key": "k-c1"}, json={
        "lines": [{"project": "708К.4", "item_index": "КБ10", "quantity": "5"}]}).status_code == 200
    assert _otk(client, "КБ10") == _facts(accepted=4, rejected=1, excess="1")
    _seed_pieces(engine, "ПЗ-9", *[("Принято ОТК", True, ())] * 5)
    assert _otk(client, "КБ10") == _facts(accepted=4, rejected=1, cancelled=5)


def test_outside_pieces_are_named_only_beyond_the_cancelled_ones():
    from app.workflows.goods_qc import OtkFacts
    value = OtkFacts(accepted=9, rejected=1, cancelled=5)
    assert [(value.excess(Decimal(n), Decimal(10)), value.outside(Decimal(n), Decimal(10))) for n in (10, 15, 17)] == [
        (0, 0), (0, 0), (0, 2)]


def test_pieces_from_stock_do_not_prove_defects_in_stock_and_surplus_lots_do():
    from app.workflows.goods_qc import OtkFacts
    kb = KbProduction(
        key="720К.1|КБ1", project="720К.1", item_index="КБ1", name="Жгут", run=Decimal(10), delivered=Decimal(10),
        tasks=(TaskShare("ПЗ-1", "Выполнено", "", 10, Decimal(10)),),
    )
    good = _good("КБ1", 10, accepted=10)
    facts = IntakeFacts(projects=(PlanProjectSnapshot(project="720К.1"),), goods=(good,), production={kb.key: kb},
                        otk={kb.key: OtkFacts(accepted=9, rejected=1)})
    assert intake_rows(facts)[0].otk_excess == 1
    from_stock = replace(good, transferred=Decimal(4))  # 4 из 10 — из запаса без заказа, от цеха 6
    assert intake_rows(replace(facts, goods=(from_stock,)))[0].otk_excess == 0
    [row] = intake_rows(replace(facts, goods=(from_stock,), surplus={good.id: Decimal(4)}))
    assert (row.taken_from_shop, row.otk_excess) == (10, 1)


def test_otk_facts_take_two_queries_for_the_whole_list(intake_api):
    client, engine = intake_api
    for number in ("ПЗ-1", "ПЗ-2", "ПЗ-3"):
        _seed_pieces(engine, number, ("Принято ОТК", True, ()), ("В работе", False, (("open", None),)))
    statements: list[str] = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    event.listen(engine, "before_cursor_execute", listener)
    try:
        _rows(client)
    finally:
        event.remove(engine, "before_cursor_execute", listener)
    [reviews] = [sql for sql in statements if "production_qc_reviews" in sql]
    # Последняя попытка ищется только у заданий открытых проектов, а не по всей истории ОТК.
    assert reviews.count("production_tasks.project IN") == 2
    assert sum("FROM production_serials" in sql for sql in statements) == 1
