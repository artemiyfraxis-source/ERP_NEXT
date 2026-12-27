"""Арбитр ERP (ARCH-TRACK-3, C2): события модулей → задачи модулям, идемпотентно через outbox; сам закрывает сделанное."""

from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app import outbox_worker
# `warehouse_label_jobs.batch_id` ссылается на таблицу этого модуля: без импорта файл в одиночку не строит схему.
from app.modules.warehouse import marking_profiles as _marking_profiles  # noqa: F401
from app.modules.fulfillment.application import (
    BindLotCommand,
    CreateFulfillmentCommand,
    MarkReadyCommand,
    IssueCommand,
    VersionedFulfillmentCommand,
    bind_lot,
    complete_kit,
    create_fulfillment,
    issue_fulfillment,
    mark_ready,
)
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentLine, Receiver
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.operations.application import CloseProjectTaskCommand, close_project_task, reopen_project_task
from app.modules.operations.domain import ProjectTask, ProjectTaskStatus
from app.modules.operations.infrastructure import ProjectTaskRow, SqlAlchemyOperationsUnitOfWork
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import ProductionOperation
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionTaskRow, SqlAlchemyProductionUnitOfWork
from app.modules.production.quality import DecideQcRejectionCommand, InspectBoxCommand, decide_qc_rejection, inspect_box
from app.modules.production.traceability import BoxStatus, DefectDisposition, ProductionBox
from app.modules.shipping.application import (
    AcceptGoodCommand,
    CreateShipmentCommand,
    RegisterGoodCommand,
    RequestedGood,
    accept_good,
    create_shipment,
    register_good,
)
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.application import (
    ChangeProjectTechcardCommand,
    CreateProjectTechcardCommand,
    RebuildProjectTechcardCommand,
    create_project_techcard,
    issue_project_techcard,
    rebuild_project_techcard,
)
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.kitsets import KitAssembly, Kitset
from app.modules.warehouse.domain import StockLot
from app.shared.events import AuditEvent
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyAuditRepository, create_schema
from app.workflows.arbiter import (
    AUTO_CLOSER,
    followed_up,
    TOPIC,
    PoisonTriggerMessage,
    Trigger,
    apply_trigger,
    close_followed_up,
    dispatch_next_trigger,
    feed_triggers,
)
from app.workflows.project_track import project_track
from tests.factories import Actor

PROJECT = "708К.4"
ACTOR = Actor(name="Технолог", department="Производство")
MASTER = Actor(name="Мастер", department="Производство")


def at(day: int, hour: int = 10) -> datetime:
    return datetime(2026, 9, day, hour, 0)


@pytest.fixture()
def erp():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    yield SimpleNamespace(
        sessions=sessions,
        techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
        fulfillment=lambda: SqlAlchemyFulfillmentUnitOfWork(sessions),
        production=lambda: SqlAlchemyProductionUnitOfWork(sessions),
        shipping=lambda: SqlAlchemyShippingUnitOfWork(sessions),
        operations=lambda: SqlAlchemyOperationsUnitOfWork(sessions),
    )
    engine.dispose()


# ── Действия модулей — их собственными сценариями, со своими событиями журнала ──


def issue_techcard(erp, index="КБ1", now=at(20), batch=None):
    card = create_project_techcard(CreateProjectTechcardCommand(
        project=PROJECT, item_index=index, product_name="Жгут питания", source_calculation="", deadline=None,
        actor=ACTOR, now=now,
    ), erp.techcards())
    card = rebuild_project_techcard(RebuildProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=ACTOR, now=now,
        document={"operations": [{"code": "10", "connector": "A", "name": "Резка"}],
                  **({"kit": {"part_quantity": str(batch)}} if batch is not None else {})},
    ), erp.techcards())
    return issue_project_techcard(ChangeProjectTechcardCommand(
        card_id=card.id, expected_version=card.version, actor=ACTOR, now=now,
    ), erp.techcards())


def set_run(sessions, run, project=PROJECT, now=at(22)):
    """Тираж КБ1 в карточке проекта — тот, по которому считают доска и предел запуска."""
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        uow.kitsets.save(Kitset(project, "ООО Заказчик", "", (KitAssembly("КБ1", "Жгут", Decimal(run), ()),), now, "Технолог", now))
        uow.commit()


def write_off(sessions, job_id, accepted, rejected, now=at(24)):
    """Коробка последней операции сдана, ОТК принял `accepted` и списал `rejected` — настоящими командами приёмки и решения."""
    with sessions() as session:
        if session.get(IdentityUserRow, ACTOR.id) is None:
            session.add(IdentityUserRow(id=ACTOR.id, login="otk", email="otk@example.test", name=ACTOR.name, department="ОТК",
                                        role="staff", site="ЦАР", active=True))
            session.commit()
    with SqlAlchemyProductionUnitOfWork(sessions) as uow:
        job = uow.production.get(job_id)
        final = job.final_operation
        box = ProductionBox(
            id=uuid4(), number=f"{uuid4().int % 10**6:06d}-1", version=1, task_id=job.id, operation_id=final.id, item=job.item,
            operation_position=final.position, operator_id=ACTOR.id, quantity=Decimal(accepted + rejected), consumed=Decimal(0),
            reserved=Decimal(0), status=BoxStatus.OPERATOR_CLOSED, created_at=now, closed_at=now, closed_by=ACTOR.name)
        uow.boxes.save(box)
        uow.commit()
    _box, inspection, _serials = inspect_box(InspectBoxCommand(
        box_id=box.id, expected_version=1, accepted=accepted, rejected=rejected, defect_character="4.6.16 Маркировка",
        defect_description="смазана", instrument_ids=(), actor=ACTOR, now=now), SqlAlchemyProductionUnitOfWork(sessions))
    decide_qc_rejection(DecideQcRejectionCommand(
        inspection_id=inspection.id, disposition=DefectDisposition.SCRAP, act_reference="Акт 1", actor=ACTOR, now=now,
    ), SqlAlchemyProductionUnitOfWork(sessions))


def issue_kit(erp, purpose=f"{PROJECT} · КБ1 · Жгут питания", now=at(22), kind=FulfillmentKind.MAIN, kb_quantity=None):
    lot = StockLot.create(
        warehouse="ЦАР", grn=f"FRX.26.{uuid4().int % 10**7:07d}", package="П1", name="Корпус Molex",
        item_type="Комплектующие", purpose="Склад", unit="шт", quantity=Decimal("10"), storage_location="1F4",
        source_receiving_ids=(f"receiving-{uuid4()}",),
    )
    with erp.fulfillment() as uow:
        uow.warehouse.add(lot)
        uow.commit()
    kit = create_fulfillment(CreateFulfillmentCommand(
        idempotency_key=f"arbiter:{uuid4()}", purpose=purpose, deadline=date(2026, 10, 20),
        lines=(FulfillmentLine.create(article="43025-0400", name="Корпус Molex", unit="шт", requirement=Decimal("4")),),
        actor=ACTOR, now=now, kind=kind, kb_quantity=kb_quantity,
    ), erp.fulfillment())
    kit = bind_lot(BindLotCommand(
        request_id=kit.id, expected_version=kit.version, line_id=kit.lines[0].id, lot_id=lot.id, actor=ACTOR, now=now,
    ), erp.fulfillment())
    kit = complete_kit(VersionedFulfillmentCommand(kit.id, kit.version, ACTOR, now), erp.fulfillment())
    kit = mark_ready(MarkReadyCommand(
        request_id=kit.id, expected_version=kit.version, handout_location="Полка 1", actor=ACTOR, now=now,
    ), erp.fulfillment())
    return issue_fulfillment(IssueCommand(kit.id, kit.version, ACTOR, now, Receiver.of("Мастер")), erp.fulfillment())


def register(erp, index="КБ1"):
    return register_good(RegisterGoodCommand(
        project=PROJECT, item_index=index, customer="ООО Заказчик", article=f"{PROJECT}{index}", name="Жгут",
        ordered=Decimal("10"), unit="шт", note="", actor=ACTOR, now=at(19),
    ), erp.shipping())


def accept(erp, good, now=at(25)):
    with erp.shipping() as uow:
        good = uow.goods.get(good.id)
    return accept_good(AcceptGoodCommand(
        good_id=good.id, expected_version=good.version, quantity=Decimal("1"), received_at=now.date(),
        actor=ACTOR, now=now,
    ), erp.shipping())


def launch(erp, kit=None, item="КБ1", now=at(23), techcard_id=None):
    operation = ProductionOperation.create(
        position=1, code="OP-01", stage="Разделка", description="Подготовить кабель",
        seconds_per_unit=Decimal("60"), setup_seconds=Decimal("0"), quantity=2,
    )
    return launch_production(LaunchProductionCommand(
        idempotency_key=f"arbiter:{uuid4()}", project=PROJECT, item=item, name="Жгут", quantity=2,
        fulfillment_request_id=kit.id if kit is not None else None, deadline=date(2026, 10, 20),
        operations=(operation,), actor=MASTER, now=now, techcard_id=techcard_id,
    ), erp.production())


def ship(erp, good, now=at(26)):
    from app.modules.shipping.domain import PackPermission
    with erp.shipping() as uow:
        uow.pack_permissions.add(PackPermission(good.project, good.item_index, good.ordered, 1, ACTOR.name, now))
        uow.commit()
    return create_shipment(CreateShipmentCommand(
        customer="ООО Заказчик", receiver="ООО Заказчик", shipping_point="Москва, склад 3", contact="", phone="",
        terms=None, carrier="", deadline=None, upd_type=None, upd_number="", upd_date=None, upd_url="", note="",
        lines=(RequestedGood(good.id, Decimal("1")),), actor=ACTOR, now=now, grant_pack=True,
    ), erp.shipping())


# ── Арбитр ───────────────────────────────────────────────────────────────


def run(erp, now=at(30)):
    """Один проход воркера: события → очередь арбитра → задачи."""
    fed = feed_triggers(now, erp.sessions)
    handled = []
    while (dispatched := dispatch_next_trigger(now, erp.sessions)) is not None:
        handled.append(dispatched)
    return fed, handled


def tasks(erp, **filters):
    with erp.operations() as uow:
        return uow.project_tasks.list(**filters)


def rows(items):
    return [(task.kind, task.module, task.title, task.project, task.item_index, task.status.value) for task in items]


def event_id(erp, event_type):
    with erp.sessions() as session:
        return session.scalar(select(AuditEventRow.id).where(AuditEventRow.event_type == event_type))


def test_each_trigger_creates_exactly_one_task_for_its_module(erp):
    issue_techcard(erp, now=at(20))
    issue_kit(erp, now=at(22))
    accept(erp, register(erp), now=at(25))

    fed, handled = run(erp)

    assert fed == 3 and len(handled) == 3
    assert rows(tasks(erp)) == [
        ("plan_item", "production", "Поставить в план: 708К.4 КБ1", PROJECT, "КБ1", "open"),
        ("launch_task", "production", "Задание можно запускать: 708К.4 КБ1", PROJECT, "КБ1", "open"),
        ("ship_goods", "shipping", "Оформить отгрузку: 708К.4 КБ1", PROJECT, "КБ1", "open"),
    ]
    by_kind = {task.kind: task for task in tasks(erp)}
    for kind, event_type in (("plan_item", "techcards.project_issued"), ("launch_task", "fulfillment.issued"),
                             ("ship_goods", "shipping.good_accepted")):
        assert by_kind[kind].source_event_id == event_id(erp, event_type)
        assert by_kind[kind].source_type == event_type
    # Время задачи — время события, а не обработки.
    assert [task.created_at for task in tasks(erp)] == [at(20), at(22), at(25)]


def test_other_events_of_the_same_modules_are_not_triggers(erp):
    card = create_project_techcard(CreateProjectTechcardCommand(
        project=PROJECT, item_index="КБ1", product_name="Жгут", source_calculation="", deadline=None,
        actor=ACTOR, now=at(20),
    ), erp.techcards())
    assert card is not None
    register(erp)

    assert run(erp) == (0, [])
    assert tasks(erp) == []


def test_replaying_the_same_event_creates_no_task(erp):
    issue_techcard(erp)
    run(erp)
    first = tasks(erp)

    # Повторная подача: событие уже в очереди — второй раз не встаёт.
    assert feed_triggers(at(30), erp.sessions) == 0
    # Сообщение переотправлено (сбой после записи задачи) — задача та же.
    with erp.sessions() as session:
        session.get(OutboxMessageRow, first[0].source_event_id).published_at = None
        session.commit()
    replay = dispatch_next_trigger(at(30), erp.sessions)
    assert replay is not None and replay.task is None
    # Outbox почищен и событие пришло заново под другим ключом — всё равно ни одной новой задачи.
    with erp.sessions() as session:
        row = session.get(AuditEventRow, first[0].source_event_id)
        trigger = Trigger(row.id, row.event_type, row.aggregate_id, row.occurred_at, dict(row.details))
        session.add(OutboxMessageRow(
            id=uuid4(), topic=TOPIC, idempotency_key=f"replay:{row.id}", created_at=at(30), payload=trigger.payload(),
            attempt_count=0,
        ))
        session.commit()
        assert apply_trigger(session, trigger) is None
    assert dispatch_next_trigger(at(30), erp.sessions).task is None

    assert tasks(erp) == first


def test_the_database_refuses_a_second_task_from_the_same_event(erp):
    issue_techcard(erp)
    run(erp)
    task = tasks(erp)[0]

    with erp.sessions() as session:
        session.add(ProjectTaskRow(**{
            **ProjectTask.create(
                project=PROJECT, item_index="КБ2", module="production", kind=task.kind, title="Дубль",
                source_event_id=task.source_event_id, source_type=task.source_type, subject_id=None, created_at=at(30),
            ).__dict__, "status": "open",
        }))
        with pytest.raises(IntegrityError):
            session.commit()


def test_one_open_task_per_item_until_it_is_closed(erp):
    good = register(erp)
    accept(erp, good, now=at(24))
    accept(erp, good, now=at(25))
    run(erp)
    assert len(tasks(erp)) == 1

    close_project_task(CloseProjectTaskCommand(tasks(erp)[0].id, ACTOR, at(26)), erp.operations())
    accept(erp, good, now=at(27, 9))
    run(erp)

    assert [(task.status.value, task.created_at) for task in tasks(erp)] == [("done", at(24)), ("open", at(27, 9))]


def test_tasks_close_themselves_when_the_follow_up_happens(erp):
    issue_techcard(erp, now=at(20))
    kit = issue_kit(erp, now=at(22))
    good = register(erp)
    accept(erp, good, now=at(25))
    run(erp)
    assert close_followed_up(at(30), erp.sessions) == 0

    launch(erp, kit, now=at(26))
    assert close_followed_up(at(30, 11), erp.sessions) == 2

    by_kind = {task.kind: task for task in tasks(erp)}
    assert by_kind["plan_item"].status is ProjectTaskStatus.DONE
    assert by_kind["launch_task"].status is ProjectTaskStatus.DONE
    assert (by_kind["launch_task"].closed_by, by_kind["launch_task"].closed_at) == (AUTO_CLOSER, at(30, 11))
    assert by_kind["ship_goods"].is_open

    ship(erp, good, now=at(27))
    assert close_followed_up(at(30, 12), erp.sessions) == 1
    assert all(not task.is_open for task in tasks(erp))
    assert close_followed_up(at(30, 13), erp.sessions) == 0


def test_launch_for_the_project_and_item_closes_the_task_without_the_kit_link(erp):
    issue_kit(erp, now=at(22))
    run(erp)

    launch(erp, kit=None, item="708К.4.КБ1", now=at(23))

    assert close_followed_up(at(30), erp.sessions) == 1


def test_a_follow_up_before_the_trigger_does_not_close_a_new_task(erp):
    good = register(erp)
    accept(erp, good, now=at(24))
    run(erp)
    ship(erp, good, now=at(25))
    assert close_followed_up(at(30), erp.sessions) == 1

    accept(erp, good, now=at(27))
    run(erp)

    assert close_followed_up(at(30, 11), erp.sessions) == 0
    assert [task.status.value for task in tasks(erp)] == ["done", "open"]


def test_no_task_when_the_follow_up_already_happened_before_the_arbiter_ran(erp):
    kit = issue_kit(erp, now=at(22))
    launch(erp, kit, now=at(23))

    fed, handled = run(erp)

    assert fed == 1 and [item.task for item in handled] == [None]
    assert tasks(erp) == []


def test_a_kit_without_a_project_gets_no_task_and_its_event_is_done(erp):
    issue_kit(erp, purpose="Ремонт стенда", now=at(22))

    fed, handled = run(erp)

    assert fed == 1 and handled[0].task is None
    assert tasks(erp) == []
    with erp.sessions() as session:
        message = session.get(OutboxMessageRow, handled[0].message_id)
        assert message.published_at is not None and message.dead_lettered_at is None


def test_a_box_handed_from_the_shop_floor_also_asks_for_shipping(erp):
    good = register(erp, "КБ2")
    box_id = uuid4()
    with erp.sessions() as session:
        # Событие ровно того вида, что пишет `handoff_box` (production/execution.py): агрегат — коробка.
        SqlAlchemyAuditRepository(session).add(AuditEvent(
            id=uuid4(), aggregate_id=box_id, event_type="production.box_handed_to_finished_goods", actor=MASTER,
            occurred_at=at(28), details={"finished_good_id": str(good.id), "grn": "ГП-1", "quantity": "2"},
        ))
        session.commit()

    run(erp)

    assert rows(tasks(erp)) == [("ship_goods", "shipping", "Оформить отгрузку: 708К.4 КБ2", PROJECT, "КБ2", "open")]
    assert tasks(erp)[0].subject_id == good.id


def test_a_broken_trigger_is_dead_lettered(erp):
    message_id = uuid4()
    with erp.sessions() as session:
        session.add(OutboxMessageRow(
            id=message_id, topic=TOPIC, idempotency_key=f"broken:{message_id}", created_at=at(30),
            payload={"event_type": "fulfillment.issued"}, attempt_count=0,
        ))
        session.commit()

    with pytest.raises(PoisonTriggerMessage) as error:
        dispatch_next_trigger(at(30), erp.sessions)

    assert error.value.message_id == message_id
    with erp.sessions() as session:
        assert session.get(OutboxMessageRow, message_id).dead_lettered_at is not None
    assert dispatch_next_trigger(at(30), erp.sessions) is None


def test_the_worker_feeds_dispatches_and_closes(erp, monkeypatch):
    kit = issue_kit(erp, now=at(22))

    outbox_worker.run_arbiter(erp.sessions)
    outbox_worker.drain_available(erp.sessions)

    assert [task.kind for task in tasks(erp, status="open")] == ["launch_task"]
    with erp.sessions() as session:
        assert session.scalar(select(func.count()).select_from(OutboxMessageRow).where(
            OutboxMessageRow.topic == TOPIC, OutboxMessageRow.published_at.is_(None),
        )) == 0

    launch(erp, kit, now=at(23))
    # Автозакрытие — не чаще раза в ARBITER_CLOSE_INTERVAL_SECONDS: только что было, ждёт.
    monkeypatch.setattr(outbox_worker, "_last_arbiter_close", outbox_worker.time.monotonic())
    assert outbox_worker.run_arbiter(erp.sessions) == 0
    monkeypatch.setattr(outbox_worker, "_last_arbiter_close", float("-inf"))
    assert outbox_worker.run_arbiter(erp.sessions) == 1
    assert tasks(erp, status="open") == []


def test_the_track_shows_tasks_as_their_own_section(erp):
    issue_techcard(erp, now=at(20))
    run(erp)

    entries = project_track(PROJECT, techcards=erp.techcards, tasks=erp.operations)
    track = [(item.module, item.kind, item.ref, item.status, item.item_index) for item in entries]
    assert track[-2:] == [
        ("Техкарты", "Техкарта выдана", f"{PROJECT}КБ1", "Выдана", "КБ1"),
        ("Задачи", "Поставить в план: 708К.4 КБ1", "Производство", "Открыта", "КБ1"),
    ]

    close_project_task(CloseProjectTaskCommand(tasks(erp)[0].id, MASTER, at(21)), erp.operations())
    entries = project_track("708K.4", tasks=erp.operations)
    assert [(item.module, item.status) for item in entries] == [("Задачи", "Закрыта")]


def _pack_into(erp, good, shipment, now, key):
    from app.modules.shipping.application import ProjectShipCommand, ProjectShipLine, ship_project
    with erp.shipping() as uow:
        good, shipment = uow.goods.get(good.id), uow.shipments.get(shipment.id)
    return ship_project(ProjectShipCommand(
        idempotency_key=key, project=PROJECT, lines=(ProjectShipLine(good.id, good.version, Decimal("1")),),
        addressee_version=0, addressee_fields={}, deadline=None, upd_number="", upd_date=None, upd_file=None,
        ship=False, as_manager=True, actor=ACTOR, now=now, shipment_id=shipment.id, shipment_version=shipment.version,
    ), erp.shipping()).shipment


def _merge(erp, source, into, now):
    from app.modules.shipping.application import MergeShipmentsCommand, merge_shipments
    with erp.shipping() as uow:
        source, into = uow.shipments.get(source.id), uow.shipments.get(into.id)
    return merge_shipments(MergeShipmentsCommand(
        shipment_id=source.id, expected_version=source.version, actor=ACTOR, now=now,
        into_id=into.id, into_version=into.version,
    ), erp.shipping())


def test_503k7_packing_into_the_open_shipment_closes_the_new_task(erp):
    """503К.7 (владелец 03.12.2026): КБ2 упакована вчера, КБ1 принята сегодня и упакована в ту же отправку."""
    first, second = register(erp, "КБ1"), register(erp, "КБ2")
    accept(erp, second, now=at(24))
    run(erp)
    open_shipment = ship(erp, second, now=at(25))
    assert close_followed_up(at(25, 11), erp.sessions) == 1
    accept(erp, first, now=at(27))
    run(erp)
    assert close_followed_up(at(27, 11), erp.sessions) == 0

    _pack_into(erp, first, open_shipment, at(28), "kb1-into")

    assert close_followed_up(at(28, 11), erp.sessions) == 1
    assert all(not task.is_open for task in tasks(erp))


def test_a_newer_shipment_merged_away_still_counts_but_an_old_one_merged_in_does_not(erp):
    first, second = register(erp, "КБ1"), register(erp, "КБ2")
    accept(erp, first, now=at(23))
    accept(erp, second, now=at(24))
    run(erp)
    early = ship(erp, first, now=at(24, 12))  # КБ1 упакована до своей новой задачи
    old = ship(erp, second, now=at(25))
    close_followed_up(at(25, 11), erp.sessions)
    accept(erp, first, now=at(27))
    run(erp)
    # Новая отправка КБ1 после задачи — и сразу объединена в старую, до прохода арбитра.
    newer = ship(erp, first, now=at(28))
    _merge(erp, newer, old, at(28, 12))
    assert close_followed_up(at(28, 13), erp.sessions) == 1

    accept(erp, first, now=at(29))
    run(erp)
    # Объединение старой упаковки КБ1 (до задачи) само ничего не упаковывает — задача открыта.
    _merge(erp, early, old, at(29, 12))
    assert close_followed_up(at(29, 13), erp.sessions) == 0
    assert [task.status.value for task in tasks(erp) if task.item_index == "КБ1"].count("open") == 1


# ── Узкое правило для заданий, запущенных раньше задачи (ветка arbiter-close-1210) ──


def closes(erp):
    """События журнала, которыми арбитр закрывал задачи: (задача, правило, задание)."""
    with erp.sessions() as session:
        return [
            (row.aggregate_id, row.details["rule"], row.details.get("job"))
            for row in session.scalars(select(AuditEventRow).where(
                AuditEventRow.event_type == "operations.project_task_closed", AuditEventRow.actor_name == AUTO_CLOSER,
            ).order_by(AuditEventRow.occurred_at))
        ]


def finish(erp, job, when=at(28)):
    with erp.sessions() as session:
        row = session.get(ProductionTaskRow, job.id)
        row.status, row.finished_at, row.finished_by, row.finish_basis = "Выполнено", when, "Мастер", "stages"
        session.commit()


def test_owner_case_a_job_launched_without_a_kit_before_the_kit_closes_its_launch_task(erp):
    kit = issue_kit(erp, now=at(22))
    run(erp)
    (task,) = tasks(erp)
    # 663К.2, 07.12: задания запустили без комплекта утром, комплекты выдали днём — задача висела.
    job = launch(erp, kit=None, now=at(21))

    assert close_followed_up(at(30), erp.sessions) == 1

    (closed,) = tasks(erp)
    assert (closed.status, closed.closed_by, closed.closed_at) == (ProjectTaskStatus.DONE, AUTO_CLOSER, at(30))
    assert closes(erp) == [(task.id, "running_without_kit", job.number)]
    with erp.sessions() as session:
        event = session.scalar(select(AuditEventRow).where(AuditEventRow.aggregate_id == task.id))
    assert (event.actor_department, event.details) == ("Система", {
        "kind": "launch_task", "project": PROJECT, "item_index": "КБ1", "rule": "running_without_kit",
        "reason": f"Задание {job.number} по КБ запущено без комплекта до его выдачи и ещё идёт",
        "job": job.number, "job_id": str(job.id),
    })
    assert kit.id == task.subject_id


def test_a_kit_issued_while_a_kitless_job_runs_gets_no_launch_task(erp):
    launch(erp, kit=None, now=at(21))
    issue_kit(erp, now=at(22))

    run(erp)

    assert tasks(erp) == []


def test_a_second_kit_while_another_kits_job_runs_keeps_its_launch_task(erp):
    first = issue_kit(erp, now=at(21))
    launch(erp, first, now=at(21, 12))  # первая партия — по комплекту A
    issue_kit(erp, purpose=f"{PROJECT} · КБ1 · Жгут питания · Довыдача: вторая партия", now=at(22),
              kind=FulfillmentKind.EXTRA)  # второй комплект — вторая партия

    run(erp)

    (task,) = tasks(erp)
    assert task.kind == "launch_task" and task.subject_id != first.id
    assert close_followed_up(at(30), erp.sessions) == 0
    assert tasks(erp)[0].is_open and closes(erp) == []


@pytest.mark.parametrize("run_now, rest", [(2, 0), (6, 4)], ids=["тираж прежний", "тираж подняли на вторую партию"])
def test_a_second_batch_of_a_counted_kit_asks_for_what_the_run_still_needs(erp, run_now, rest):
    """То же с количеством: 2 шт выданы и запущены. Довыдача при прежнем тираже — не вторая партия, доска запускать не даёт;
    тираж 6 — четыре ещё не запущены, хотя первое задание идёт. Количество заявки после выдачи остаётся 2."""
    set_run(erp.sessions, 2)
    first = issue_kit(erp, now=at(21), kb_quantity=2)
    launch(erp, first, now=at(21, 12))
    set_run(erp.sessions, run_now, now=at(21, 13))
    issue_kit(erp, purpose=f"{PROJECT} · КБ1 · Жгут питания · Довыдача: вторая партия", now=at(22), kind=FulfillmentKind.EXTRA)

    run(erp)

    assert [task.title for task in tasks(erp)] == (
        [f"Задание можно запускать: {PROJECT} КБ1 — осталось запустить {rest} шт"] if rest else [])
    assert close_followed_up(at(30), erp.sessions) == 0


def test_without_a_run_in_the_project_card_the_batch_of_the_issued_techcard_counts(erp):
    """Как у доски (`launchable.kb_runs`): в наборе тиража нет — партия выданной ЭТК, а не количество заявки."""
    issue_techcard(erp, now=at(20), batch=3)
    issue_kit(erp, now=at(22), kb_quantity=2)
    launch(erp, now=at(23))  # 2 шт

    run(erp)

    assert [task.title for task in tasks(erp) if task.kind == "launch_task"] == [
        f"Задание можно запускать: {PROJECT} КБ1 — осталось запустить 1 шт"]


def test_a_finished_kitless_job_before_the_kit_does_not_close_the_launch_task(erp):
    job = launch(erp, kit=None, now=at(21))
    finish(erp, job, when=at(21, 15))  # выполнено до выдачи комплекта — комплект на вторую партию
    issue_kit(erp, now=at(22))
    run(erp)

    assert close_followed_up(at(30), erp.sessions) == 0
    assert tasks(erp)[0].is_open


def test_a_stuck_running_job_does_not_close_plan_for_a_new_techcard_issue(erp):
    launch(erp, now=at(18))  # без техкарты (как до 0089) — висит «Запущено»
    launch(erp, now=at(19), techcard_id=uuid4())  # по прежней техкарте той же КБ — тоже висит
    issue_techcard(erp, now=at(20))

    run(erp)

    (task,) = tasks(erp)
    assert task.kind == "plan_item"
    assert close_followed_up(at(30), erp.sessions) == 0
    assert tasks(erp)[0].is_open


def test_a_job_from_the_same_techcard_closes_plan_whenever_it_was_launched(erp):
    card = issue_techcard(erp, now=at(20))
    run(erp)
    job = launch(erp, now=at(19), techcard_id=card.id)  # время задания раньше выдачи — то же ЭТК

    assert close_followed_up(at(30), erp.sessions) == 1
    assert closes(erp) == [(tasks(erp)[0].id, "card_job", job.number)]


def test_the_arbiter_pass_is_idempotent(erp):
    issue_techcard(erp, now=at(21, 12))
    issue_kit(erp, now=at(22))
    good = register(erp)
    accept(erp, good, now=at(25))
    run(erp)
    launch(erp, kit=None, now=at(21))  # запуска «после» нет: план открыт, запуск — по узкому правилу
    with erp.sessions() as session:
        found = {task.kind: why.rule for task, why in followed_up(session)}
    assert found == {"launch_task": "running_without_kit"}

    assert close_followed_up(at(30), erp.sessions) == 1
    assert close_followed_up(at(30, 11), erp.sessions) == 0
    run(erp, now=at(30, 12))
    assert close_followed_up(at(30, 13), erp.sessions) == 0

    assert [rule for _task, rule, _job in closes(erp)] == ["running_without_kit"]
    assert sorted((task.kind, task.status.value) for task in tasks(erp)) == [
        ("launch_task", "done"), ("plan_item", "open"), ("ship_goods", "open"),
    ]


def test_a_reopened_task_is_never_closed_by_the_arbiter_again(erp):
    issue_kit(erp, now=at(22))
    run(erp)
    launch(erp, kit=None, now=at(21))
    assert close_followed_up(at(30), erp.sessions) == 1
    (task,) = tasks(erp)
    admin = Actor(name="Администратор", department="Администрация")

    reopen_project_task(CloseProjectTaskCommand(task.id, admin, at(30, 11)), erp.operations())

    assert close_followed_up(at(30, 12), erp.sessions) == 0
    assert tasks(erp)[0].is_open
    close_project_task(CloseProjectTaskCommand(task.id, admin, at(30, 13)), erp.operations())
    assert tasks(erp)[0].closed_by == "Администратор"
