"""SH-10 (18.12.2026): задачи, дело по которым сделано или делать уже нечего, закрывает арбитр сам — и сам открывает
заново, когда условие пропало.

Висели в карточке: «Оформить отгрузку», когда штуки набраны в отправку, заведённую до задачи, или весь остаток ждёт
набора в открытых заявках; «Задание можно запускать», когда задание без комплекта шло при выдаче и успело закрыться;
план и запуск по КБ, которая уже принята на склад ГП целиком.

Файл идёт и на PostgreSQL (CI job migrations-pg, `ERP_TEST_POSTGRES_URL`): предфильтры сравнивают `created_at` и
`finished_at` в SQL."""

import json
import os
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool
from sqlalchemy.schema import CreateSchema, DropSchema

from app.modules.fulfillment.domain import FulfillmentKind
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.operations.application import CloseProjectTaskCommand, reopen_project_task
from app.modules.operations.domain import ProjectTask
from app.modules.operations.infrastructure import ProjectTaskRow, SqlAlchemyOperationsUnitOfWork
from app.modules.production.infrastructure import ProductionTaskRow, SqlAlchemyProductionUnitOfWork
from app.modules.shipping.application import (
    AcceptGoodCommand,
    CreateShipmentCommand,
    RequestedGood,
    ShipmentCommand,
    accept_good,
    cancel_shipment,
    create_shipment,
    pick_shipment,
)
from app.modules.shipping.domain import PackPermission
from app.modules.shipping.infrastructure import FinishedGoodRow, SqlAlchemyShippingUnitOfWork
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.shared.events import AuditEvent
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyAuditRepository, create_schema
from app.workflows import arbiter
from app.workflows.arbiter import (
    LAUNCH,
    PLAN,
    PORTIONS_SINCE,
    REOPENED_BY_RULE_EVENT,
    close_followed_up,
    feed_triggers,
    followed_up,
    main,
    plan_pass,
    preview,
    reopen_candidates,
    run_command,
)
from tests.workflows.test_arbiter import (
    ACTOR,
    PROJECT,
    accept,
    at,
    closes,
    finish,
    issue_kit,
    issue_techcard,
    launch,
    register,
    run,
    set_run,
    ship,
    tasks,
    write_off,
)


def _namespace(sessions):
    return SimpleNamespace(
        sessions=sessions,
        techcards=lambda: SqlAlchemyTechcardsUnitOfWork(sessions),
        fulfillment=lambda: SqlAlchemyFulfillmentUnitOfWork(sessions),
        production=lambda: SqlAlchemyProductionUnitOfWork(sessions),
        shipping=lambda: SqlAlchemyShippingUnitOfWork(sessions),
        operations=lambda: SqlAlchemyOperationsUnitOfWork(sessions),
    )


def _pg_url():
    raw = os.environ.get("ERP_TEST_POSTGRES_URL")
    if raw is None:
        pytest.skip("ERP_TEST_POSTGRES_URL is not set (arbiter rules not verified on PostgreSQL)")
    url = make_url(raw)
    if url.drivername not in {"postgresql", "postgresql+psycopg"} or url.host not in {"localhost", "127.0.0.1", "::1"} \
            or url.database != "erp_stock_test" or url.query:
        pytest.fail("Arbiter PostgreSQL tests require loopback PostgreSQL, database erp_stock_test, no URL options")
    return url.set(drivername="postgresql+psycopg")


@pytest.fixture(params=["sqlite", "postgres"])
def erp(request):
    if request.param == "sqlite":
        engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        create_schema(engine)
        yield _namespace(sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
        engine.dispose()
        return
    url = _pg_url()
    schema = f"erp_arbiter_{uuid4().hex}"
    options = {"connect_timeout": 5, "options": "-cstatement_timeout=20000 -clock_timeout=15000"}
    admin = create_engine(url, poolclass=NullPool, connect_args=options)
    engine = create_engine(url, poolclass=NullPool, connect_args={**options, "options": options["options"] + f" -csearch_path={schema}"})
    created = False
    try:
        with admin.begin() as connection:
            connection.execute(CreateSchema(schema))
        created = True
        create_schema(engine)
        yield _namespace(sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    finally:
        engine.dispose()
        if created:
            with admin.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True))
        admin.dispose()


def accept_n(erp, good, quantity, now):
    with erp.shipping() as uow:
        current = uow.goods.get(good.id)
    return accept_good(AcceptGoodCommand(
        good_id=current.id, expected_version=current.version, quantity=Decimal(quantity), received_at=now.date(),
        actor=ACTOR, now=now,
    ), erp.shipping())


def cancel(erp, shipment, now):
    with erp.shipping() as uow:
        current = uow.shipments.get(shipment.id)
    return cancel_shipment(ShipmentCommand(current.id, current.version, ACTOR, now), erp.shipping())


def reasons(erp):
    with erp.sessions() as session:
        return [row["reason"] for row in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "operations.project_task_closed").order_by(AuditEventRow.occurred_at))]


def request_shipment(erp, good, quantity="2", now=at(24)):
    """Менеджер заводит заявку на отгрузку заранее: штук ещё нет, заявка «Новая» и ждёт набора."""
    with erp.shipping() as uow:
        uow.pack_permissions.add(PackPermission(good.project, good.item_index, good.ordered, 1, ACTOR.name, now))
        uow.commit()
    return create_shipment(CreateShipmentCommand(
        customer="ООО Заказчик", receiver="ООО Заказчик", shipping_point="Москва, склад 3", contact="", phone="",
        terms=None, carrier="", deadline=None, upd_type=None, upd_number="", upd_date=None, upd_url="", note="",
        lines=(RequestedGood(good.id, Decimal(quantity)),), actor=ACTOR, now=now, grant_pack=True, no_docs=True,
    ), erp.shipping())


def ship_task(erp):
    return next(task for task in tasks(erp) if task.kind == "ship_goods")


def set_good(erp, good, **values):
    with erp.sessions() as session:
        row = session.get(FinishedGoodRow, good.id)
        for name, value in values.items():
            setattr(row, name, Decimal(value))
        session.commit()


# ── «Оформить отгрузку» ──────────────────────────────────────────────────


def test_a_request_waiting_for_pieces_means_the_shipment_is_drawn_up(erp):
    good = register(erp)
    shipment = request_shipment(erp, good, now=at(24))
    assert shipment.lines[0].picked == 0  # штук на складе ещё нет

    accept(erp, good, now=at(25))
    fed, handled = run(erp)

    # Заявка уже ждёт эти штуки — задачи нет.
    assert fed == 1 and handled[0].task is None
    assert tasks(erp) == []


def test_pieces_picked_into_an_older_shipment_close_the_task(erp):
    good = register(erp)
    accept(erp, good, now=at(24))
    run(erp)
    shipment = request_shipment(erp, good, quantity="1", now=at(23, 12))
    # Заявка заведена до приёмки и уже набрана — закрывает не «после задачи», а то, что ГП больше не лежит.
    assert shipment.lines[0].picked == 1
    with erp.sessions() as session:
        assert [(task.kind, why.rule) for task, why in followed_up(session)] == [("ship_goods", "all_picked")]

    assert close_followed_up(at(30), erp.sessions) == 1
    assert closes(erp)[0][1] == "all_picked"


def old_ship_task(erp, good, now):
    """Задача, поставленная до правила SH-10 (в базе такие есть): кладётся прямо в таблицу задач."""
    with erp.operations() as uow:
        uow.project_tasks.add(ProjectTask.create(
            project=PROJECT, item_index="КБ1", module="shipping", kind="ship_goods",
            title=f"Оформить отгрузку: {PROJECT} КБ1", source_event_id=uuid4(), source_type="shipping.good_accepted",
            subject_id=good.id, created_at=now,
        ))
        uow.commit()


def test_an_old_task_closes_while_its_request_waits_and_stays_closed_after_the_pick(erp):
    good = register(erp)
    shipment = request_shipment(erp, good, now=at(23))  # заявка на 2
    accept(erp, good, now=at(25))  # остаток 1 — заявка покрывает
    old_ship_task(erp, good, at(25))
    with erp.sessions() as session:
        assert [why.rule for _task, why in followed_up(session)] == ["awaiting_pick"]

    assert close_followed_up(at(30), erp.sessions) == 1
    assert reasons(erp) == [f"Остаток 1 ждёт набора в открытых заявках: {shipment.number}"]

    with erp.shipping() as uow:
        current = uow.shipments.get(shipment.id)
    pick_shipment(ShipmentCommand(current.id, current.version, ACTOR, at(30, 11)), erp.shipping())
    assert close_followed_up(at(30, 12), erp.sessions) == 0  # набрано — теперь «всё в отправках», задача закрыта
    assert not ship_task(erp).is_open


def test_a_request_for_2_of_10_accepted_does_not_close_the_task(erp):
    good = register(erp)  # заказано 10
    request_shipment(erp, good, quantity="2", now=at(23))
    accept_n(erp, good, "10", at(25))
    run(erp)

    # Остаток 10, заявка ждёт 2 — 8 штук никто не оформил.
    assert ship_task(erp).is_open
    assert close_followed_up(at(30), erp.sessions) == 0


def test_the_rest_covered_exactly_by_two_waiting_requests(erp):
    good = register(erp)
    first = request_shipment(erp, good, quantity="3", now=at(22))
    second = request_shipment(erp, good, quantity="7", now=at(23))
    accept_n(erp, good, "10", at(25))
    old_ship_task(erp, good, at(25))

    assert close_followed_up(at(30), erp.sessions) == 1  # 3 + 7 = остаток 10 — ровно
    assert reasons(erp) == [f"Остаток 10 ждёт набора в открытых заявках: {first.number}, {second.number}"]


def test_one_short_of_the_rest_keeps_the_task(erp):
    good = register(erp)
    request_shipment(erp, good, quantity="3", now=at(22))
    request_shipment(erp, good, quantity="6", now=at(23))
    accept_n(erp, good, "10", at(25))
    old_ship_task(erp, good, at(25))

    assert close_followed_up(at(30), erp.sessions) == 0  # 9 из 10


def test_pieces_left_on_the_shelf_keep_the_task(erp):
    good = register(erp)
    accept(erp, good, now=at(24))
    run(erp)
    ship(erp, good, now=at(25))
    close_followed_up(at(25, 11), erp.sessions)
    accept(erp, good, now=at(27))
    run(erp)

    # Прежняя отправка набрана целиком и новых штук не ждёт: принятое вчера лежит — оформлять надо.
    assert close_followed_up(at(30), erp.sessions) == 0
    assert [task.status.value for task in tasks(erp)] == ["done", "open"]


def test_a_cancelled_request_does_not_count_as_waiting(erp):
    good = register(erp)
    shipment = request_shipment(erp, good, now=at(23))
    cancel(erp, shipment, at(23, 12))
    accept(erp, good, now=at(25))
    run(erp)

    assert close_followed_up(at(30), erp.sessions) == 0
    assert ship_task(erp).is_open


# ── Обратимость: условие пропало — задача снова открыта ──────────────────


def test_cancelling_the_request_reopens_the_task_and_a_full_request_closes_it_again(erp):
    good = register(erp)
    shipment = request_shipment(erp, good, now=at(23))
    accept(erp, good, now=at(25))
    old_ship_task(erp, good, at(25))
    assert close_followed_up(at(26), erp.sessions) == 1

    cancel(erp, shipment, at(27))
    assert close_followed_up(at(27, 11), erp.sessions) == 1  # открыта заново
    task = ship_task(erp)
    assert task.is_open and task.closed_by == ""
    with erp.sessions() as session:
        event = session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == REOPENED_BY_RULE_EVENT))
    assert (event.aggregate_id, event.actor_name, event.details["rule"]) == (task.id, "Арбитр ERP", "awaiting_pick")
    assert close_followed_up(at(27, 12), erp.sessions) == 0  # идемпотентно

    request_shipment(erp, good, quantity="1", now=at(28))  # заявка на весь остаток — набрана сразу
    assert close_followed_up(at(28, 11), erp.sessions) == 1  # открытие арбитром от автозакрытия не защищает
    assert not ship_task(erp).is_open
    with erp.sessions() as session:
        ids = list(session.scalars(select(AuditEventRow.id).where(
            AuditEventRow.aggregate_id == task.id, AuditEventRow.event_type == "operations.project_task_closed")))
    assert len(set(ids)) == 2  # второй круг — своё событие закрытия


def test_a_reorder_reopens_a_task_closed_as_made_but_a_manual_reopen_sticks(erp):
    issue_kit(erp, now=at(22))
    good = register(erp)
    run(erp)
    set_good(erp, good, ordered="1")
    accept(erp, good, now=at(24))
    assert close_followed_up(at(25), erp.sessions) == 1  # kb_made

    set_good(erp, good, ordered="5")  # дозаказ — запускать снова есть что
    assert close_followed_up(at(26), erp.sessions) == 1
    (launch_task,) = [task for task in tasks(erp) if task.kind == "launch_task"]
    assert launch_task.is_open

    set_good(erp, good, ordered="1")
    assert close_followed_up(at(27), erp.sessions) == 1  # снова сделано — снова закрыта
    reopen_project_task(CloseProjectTaskCommand(launch_task.id, ACTOR, at(27, 12)), erp.operations())
    assert close_followed_up(at(28), erp.sessions) == 0  # ручное открытие держит задачу открытой
    assert [task for task in tasks(erp) if task.kind == "launch_task"][0].is_open


def test_a_task_closed_by_a_job_is_never_reopened_by_the_rule_scan(erp):
    kit = issue_kit(erp, now=at(22))
    run(erp)
    launch(erp, kit, now=at(23))
    assert close_followed_up(at(24), erp.sessions) == 1  # kit_job — не обратимое правило
    with erp.sessions() as session:
        assert plan_pass(session).reopen == []


# ── План и запуск ────────────────────────────────────────────────────────


def test_a_kitless_job_running_at_the_kit_issue_and_finished_later_closes_the_launch_task(erp):
    issue_kit(erp, now=at(22))
    run(erp)
    job = launch(erp, kit=None, now=at(21))  # запустили утром без комплекта, комплект выдали днём
    finish(erp, job)  # успели закрыть до прохода арбитра — раньше правило требовало «ещё идёт»

    assert close_followed_up(at(30), erp.sessions) == 1
    assert closes(erp) == [(tasks(erp)[0].id, "done_without_kit", job.number)]


def test_a_kb_accepted_in_full_closes_plan_and_launch(erp):
    issue_techcard(erp, now=at(20))
    issue_kit(erp, now=at(22))
    good = register(erp)
    run(erp)
    assert close_followed_up(at(23), erp.sessions) == 0

    set_good(erp, good, ordered="2")
    accept(erp, good, now=at(24))
    accept(erp, good, now=at(25))

    assert close_followed_up(at(30), erp.sessions) == 2
    assert sorted(rule for _task, rule, _job in closes(erp)) == ["kb_made", "kb_made"]
    with erp.sessions() as session:
        reasons = {row["reason"] for row in session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "operations.project_task_closed"))}
    assert reasons == {"КБ принята на склад ГП целиком: 2 из 2"}


def test_kb_made_matches_the_project_whatever_its_spelling(erp):
    good = register(erp)  # «708К.4» кириллицей
    set_good(erp, good, ordered="1")
    accept(erp, good, now=at(21))
    with erp.operations() as uow:  # старая задача с латинской K и строчной «кб1»
        uow.project_tasks.add(ProjectTask.create(
            project="708K.4", item_index="кб1", module="production", kind="launch_task", title="Задание можно запускать",
            source_event_id=uuid4(), source_type="fulfillment.issued", subject_id=None, created_at=at(22),
        ))
        uow.commit()

    with erp.sessions() as session:
        assert [why.rule for _task, why in followed_up(session)] == ["kb_made"]


def test_a_kb_accepted_in_part_keeps_plan_and_launch(erp):
    issue_techcard(erp, now=at(20))
    issue_kit(erp, now=at(22))
    good = register(erp)  # заказано 10
    accept(erp, good, now=at(24))
    run(erp)

    assert close_followed_up(at(30), erp.sessions) == 0
    assert sorted(task.kind for task in tasks(erp) if task.is_open) == ["launch_task", "plan_item", "ship_goods"]


def test_a_reorder_after_the_kb_was_made_needs_a_launch_again(erp):
    good = register(erp)
    set_good(erp, good, ordered="1")
    accept(erp, good, now=at(21))
    issue_kit(erp, now=at(22))
    run(erp)
    assert [task.kind for task in tasks(erp)] == ["ship_goods"]  # КБ уже готова — запускать нечего

    set_good(erp, good, ordered="5")  # дозаказ
    issue_kit(erp, purpose=f"{PROJECT} · КБ1 · Жгут питания · Довыдача", now=at(26), kind=FulfillmentKind.EXTRA)
    run(erp, now=at(30, 9))

    assert sorted(task.kind for task in tasks(erp)) == ["launch_task", "ship_goods"]
    assert close_followed_up(at(30), erp.sessions) == 0


def test_the_cut_off_of_the_portion_rule_is_shop_midnight(erp):
    """Порция за секунду до 27.12.2026 00:00 по времени цеха в очередь не идёт, в 00:00 — идёт; «КБ выдана» — в любой день."""
    second = timedelta(seconds=1)
    events = {when: uuid4() for when in ("before", "at", "whole")}
    with erp.sessions() as session:
        journal = SqlAlchemyAuditRepository(session)
        for when, kind, moment in (("before", "issued_portion", PORTIONS_SINCE - second), ("at", "issued_portion", PORTIONS_SINCE),
                                   ("whole", "issued", PORTIONS_SINCE - second)):
            journal.add(AuditEvent(id=events[when], aggregate_id=uuid4(), event_type=f"fulfillment.{kind}", actor=ACTOR,
                                   occurred_at=moment, details={"after": 20, "kb_quantity": 20}))
        session.commit()

    assert feed_triggers(PORTIONS_SINCE + second, erp.sessions) == 2
    with erp.sessions() as session:
        assert set(session.scalars(select(OutboxMessageRow.id))) == {events["at"], events["whole"]}


def test_a_reorder_of_a_counted_kb_names_what_is_left_to_launch(erp):
    """Дозаказ КБ с количеством: 2 сделаны и приняты, тираж подняли до 5, выдали «Довыдачу» — осталось запустить 3."""
    set_run(erp.sessions, 2)
    good = register(erp)
    set_good(erp, good, ordered="2")
    kit = issue_kit(erp, now=at(21), kb_quantity=2)
    launch(erp, kit, now=at(21, 12))
    accept_n(erp, good, "2", at(21, 13))
    run(erp)
    assert [task.kind for task in tasks(erp)] == ["ship_goods"]

    set_run(erp.sessions, 5)
    set_good(erp, good, ordered="5")
    issue_kit(erp, purpose=f"{PROJECT} · КБ1 · Жгут питания · Довыдача", now=at(26), kind=FulfillmentKind.EXTRA)
    run(erp, now=at(30, 9))

    assert [task.title for task in tasks(erp) if task.kind == "launch_task"] == [
        f"Задание можно запускать: {PROJECT} КБ1 — осталось запустить 3 шт"]
    assert close_followed_up(at(30), erp.sessions) == 0


@pytest.mark.parametrize("in_card", [True, False], ids=["тираж в карточке", "только количество заявки"])
def test_the_rest_is_counted_and_rewritten_in_the_database(erp, in_card):
    """Тот же путь на PostgreSQL: тираж 5, запущено 2 — остаток в тексте 3, запущено ещё 2 и 2 — задача закрыта."""
    if in_card:
        set_run(erp.sessions, 5)
    issue_kit(erp, now=at(22), kb_quantity=5)
    run(erp)

    def titles():
        return [(task.title, task.status.value) for task in tasks(erp)]

    text = f"Задание можно запускать: {PROJECT} КБ1 выдана полностью — осталось запустить "
    assert titles() == [(f"{text}5 шт", "open")]
    launch(erp, now=at(23))
    assert close_followed_up(at(24), erp.sessions) == 1
    assert titles() == [(f"{text}3 шт", "open")]
    assert close_followed_up(at(24, 11), erp.sessions) == 0
    launch(erp, now=at(25))
    last = launch(erp, now=at(26))

    assert close_followed_up(at(27), erp.sessions) == 1
    assert titles() == [(f"{text}3 шт", "done")]
    assert [(rule, job) for _task, rule, job in closes(erp)] == [("run_launched", last.number)]


def test_a_piece_written_off_by_quality_control_is_left_to_launch_again(erp):
    """Тираж 5, запущено 3 и 2. ОТК списал 1 из трёх, пока задача открыта: в тексте снова на одну больше. Запущено всё —
    задача закрыта, и новое списание её не открывает: остаток показывает доска."""
    set_run(erp.sessions, 5)
    issue_kit(erp, now=at(21), kb_quantity=5)
    run(erp)
    job = launch(erp, now=at(22))
    with erp.sessions() as session:
        session.get(ProductionTaskRow, job.id).quantity = 3
        session.commit()
    text = f"Задание можно запускать: {PROJECT} КБ1 выдана полностью — осталось запустить "
    close_followed_up(at(23), erp.sessions)
    assert [task.title for task in tasks(erp)] == [f"{text}2 шт"]

    write_off(erp.sessions, job.id, 2, 1)
    assert close_followed_up(at(24, 11), erp.sessions) == 1
    assert [task.title for task in tasks(erp)] == [f"{text}3 шт"]
    launch(erp, now=at(25))
    assert close_followed_up(at(25, 11), erp.sessions) == 1
    assert [task.title for task in tasks(erp)] == [f"{text}1 шт"]
    again = launch(erp, now=at(26))
    assert close_followed_up(at(26, 11), erp.sessions) == 1
    assert closes(erp) == [(tasks(erp)[0].id, "run_launched", again.number)]

    write_off(erp.sessions, again.id, 1, 1, now=at(27))
    run(erp, now=at(27, 11))
    assert close_followed_up(at(27, 12), erp.sessions) == 0
    assert [task.status.value for task in tasks(erp)] == ["done"]


def test_the_scan_of_tasks_closed_as_made_reads_runs_only_where_the_kb_is_not_made_any_more(erp, monkeypatch):
    """Закрытые «КБ принята целиком» проверяются каждый проход, а их только прибавляется. Ответ — как у полной проверки всех
    признаков, но тиражи читаются только у КБ, которая принята уже не целиком."""
    cases = {"КБ1": ("принята", 0), "КБ2": ("дозаказ, запущено всё", 5), "КБ3": ("дозаказ, запущена часть", 2),
             "КБ4": ("приёмка откачена, не запускали", 0), "КБ5": ("принята, запущено", 5)}
    goods = {}
    with erp.operations() as uow:
        for index in cases:
            for kind in (PLAN, LAUNCH):
                uow.project_tasks.add(ProjectTask.create(
                    project=PROJECT, item_index=index, module=kind.module, kind=kind.key, title=kind.text(PROJECT, index),
                    source_event_id=uuid4(), source_type="test", subject_id=None, created_at=at(20)))
        uow.commit()
    for index in cases:
        issue_kit(erp, purpose=f"{PROJECT} · {index} · Жгут", now=at(20), kb_quantity=5)
        goods[index] = register(erp, index)
        set_good(erp, goods[index], ordered="5", accepted="5")
    assert close_followed_up(at(21), erp.sessions) == 10
    assert {rule for _task, rule, _job in closes(erp)} == {"kb_made"}
    for index in ("КБ2", "КБ3"):
        set_good(erp, goods[index], ordered="9")
    set_good(erp, goods["КБ4"], accepted="0")
    for index, (_what, launched) in cases.items():
        if launched:
            job = launch(erp, item=index, now=at(19))
            with erp.sessions() as session:
                session.get(ProductionTaskRow, job.id).quantity = launched
                session.commit()

    read = []
    real = arbiter._runs_of
    monkeypatch.setattr(arbiter, "_runs_of", lambda session, asked: read.append({task.item_index for task in asked}) or real(session, asked))
    with erp.sessions() as session:
        found = {(task.kind, task.item_index) for task, _rule in reopen_candidates(session)}
        assert read == [{"КБ2", "КБ3", "КБ4"}]
        full = {(task.kind, task.item_index) for kind in (PLAN, LAUNCH)
                for group in [[task for task in tasks(erp) if task.kind == kind.key]]
                for task in group if task.id not in kind.done(session, group)}
    assert found == full == {("plan_item", "КБ2"), ("plan_item", "КБ3"), ("plan_item", "КБ4"),
                             ("launch_task", "КБ3"), ("launch_task", "КБ4")}


# ── Команда для прогона на копии базы ────────────────────────────────────


def test_preview_lists_what_the_next_pass_closes_and_changes_nothing(erp):
    issue_kit(erp, now=at(22))
    run(erp)
    launch(erp, kit=None, now=at(21))

    text = preview(erp.sessions)

    assert text.splitlines()[:3] == ["Закроет арбитр: 1", "Откроет заново: 0", "  закрыть · launch_task · running_without_kit: 1"]
    line = text.splitlines()[3]
    assert line.startswith(f"закрыть | {PROJECT} | КБ1 | launch_task | running_without_kit | Задание ")
    assert line.endswith("| 22.09.2026")
    assert tasks(erp)[0].is_open
    assert preview(erp.sessions, "kb_made").splitlines()[:2] == ["Закроет арбитр: 0", "Откроет заново: 0"]


def test_the_command_needs_a_database(monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)

    assert main(["--dry-run"]) == 2
    assert "ERP_DATABASE_URL" in capsys.readouterr().err


def _counts(sessions):
    with sessions() as session:
        return (
            sorted(session.execute(select(ProjectTaskRow.status, func.count()).group_by(ProjectTaskRow.status)).all()),
            session.scalar(select(func.count()).select_from(AuditEventRow)),
            session.scalar(select(func.count()).select_from(OutboxMessageRow)),
        )


@pytest.fixture()
def copy_db(tmp_path, monkeypatch):
    """Файловая база (как копия прода): две задачи, одну закроет running_without_kit, другую — all_picked."""
    url = f"sqlite+pysqlite:///{(tmp_path / 'copy.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    erp = _namespace(sessionmaker(bind=engine, expire_on_commit=False, class_=Session))
    issue_kit(erp, now=at(22))
    good = register(erp)
    accept(erp, good, now=at(24))
    run(erp)
    launch(erp, kit=None, now=at(21))
    request_shipment(erp, good, quantity="1", now=at(23, 12))
    monkeypatch.setenv("ERP_DATABASE_URL", url)
    yield erp
    engine.dispose()


def test_dry_run_writes_nothing_and_keeps_the_list(copy_db, tmp_path, capsys):
    before = _counts(copy_db.sessions)
    plan = tmp_path / "plan.json"

    assert main(["--dry-run", "--json", str(plan)]) == 0

    assert _counts(copy_db.sessions) == before
    out = capsys.readouterr().out.splitlines()
    assert out[:4] == ["Закроет арбитр: 2", "Откроет заново: 0", "  закрыть · launch_task · running_without_kit: 1",
                       "  закрыть · ship_goods · all_picked: 1"]
    rows = json.loads(plan.read_text(encoding="utf-8"))
    assert [(row["action"], row["kind"], row["rule"], row["project"], row["item_index"]) for row in rows] == [
        ("close", "launch_task", "running_without_kit", PROJECT, "КБ1"), ("close", "ship_goods", "all_picked", PROJECT, "КБ1"),
    ]


def test_apply_closes_exactly_the_previewed_set_rule_by_rule(copy_db, capsys):
    assert main(["--apply", "--only-rule", "all_picked"]) == 0
    out = capsys.readouterr().out
    assert "Закроет арбитр: 1" in out and out.rstrip().endswith("Закрыто: 1\nОткрыто заново: 0")
    assert sorted((task.kind, task.status.value) for task in tasks(copy_db)) == [("launch_task", "open"), ("ship_goods", "done")]

    assert main(["--apply"]) == 0
    assert "Закрыто: 1" in capsys.readouterr().out
    assert all(not task.is_open for task in tasks(copy_db))
    assert main(["--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == ["Закроет арбитр: 0", "Откроет заново: 0"]


def test_apply_refuses_and_writes_nothing_when_the_result_differs_from_the_preview(copy_db, monkeypatch):
    import app.workflows.arbiter as arbiter
    before = _counts(copy_db.sessions)
    monkeypatch.setattr(arbiter, "apply_pass", lambda session, plan, now: (0, 0))

    text, code = run_command(copy_db.sessions, apply=True, now=datetime(2026, 9, 30, 10))

    assert code == 1 and "ОШИБКА" in text
    assert _counts(copy_db.sessions) == before
