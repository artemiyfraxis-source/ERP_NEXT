"""SH-10 (18.12.2026): задачи, дело по которым сделано или делать уже нечего, закрывает арбитр сам.

Висели в карточке: «Оформить отгрузку», когда штуки набраны в отправку, заведённую до задачи, или ждут набора в открытой
заявке; «Задание можно запускать», когда задание без комплекта шло при выдаче и успело закрыться; план и запуск по КБ,
которая уже принята на склад ГП целиком."""

from decimal import Decimal
from uuid import uuid4

from sqlalchemy import create_engine, select

from app.modules.fulfillment.domain import FulfillmentKind
from app.modules.operations.domain import ProjectTask
from app.modules.shipping.application import (
    CreateShipmentCommand,
    RequestedGood,
    ShipmentCommand,
    cancel_shipment,
    create_shipment,
    pick_shipment,
)
from app.modules.shipping.domain import PackPermission
from app.modules.shipping.infrastructure import FinishedGoodRow
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows.arbiter import close_followed_up, followed_up, main, preview
from tests.workflows.test_arbiter import (  # noqa: F401 — фикстура `erp` и сценарии модулей
    ACTOR,
    PROJECT,
    accept,
    at,
    closes,
    erp,
    issue_kit,
    issue_techcard,
    launch,
    register,
    run,
    ship,
    tasks,
)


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
    shipment = request_shipment(erp, good, now=at(23))
    accept(erp, good, now=at(25))
    old_ship_task(erp, good, at(25))
    with erp.sessions() as session:
        assert [why.rule for _task, why in followed_up(session)] == ["awaiting_pick"]

    assert close_followed_up(at(30), erp.sessions) == 1
    with erp.sessions() as session:
        reason = session.scalar(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "operations.project_task_closed"))["reason"]
    assert reason == f"Заявка на отгрузку {shipment.number} ждёт набора этой позиции"

    with erp.shipping() as uow:
        current = uow.shipments.get(shipment.id)
    pick_shipment(ShipmentCommand(current.id, current.version, ACTOR, at(30, 11)), erp.shipping())
    assert close_followed_up(at(30, 12), erp.sessions) == 0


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
    with erp.shipping() as uow:
        current = uow.shipments.get(shipment.id)
    cancel_shipment(ShipmentCommand(current.id, current.version, ACTOR, at(23, 12)), erp.shipping())
    accept(erp, good, now=at(25))
    run(erp)

    assert close_followed_up(at(30), erp.sessions) == 0
    assert ship_task(erp).is_open


# ── План и запуск ────────────────────────────────────────────────────────


def test_a_kitless_job_running_at_the_kit_issue_and_finished_later_closes_the_launch_task(erp):
    from tests.workflows.test_arbiter import finish  # «Выполнено» в 28-е число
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


# ── Команда для прогона на копии базы ────────────────────────────────────


def test_preview_lists_what_the_next_pass_closes_and_changes_nothing(erp):
    issue_kit(erp, now=at(22))
    run(erp)
    launch(erp, kit=None, now=at(21))

    text = preview(erp.sessions)

    assert text.splitlines()[:2] == ["Закроет арбитр: 1", "  launch_task · running_without_kit: 1"]
    assert "Задание можно запускать: 708К.4 КБ1 | running_without_kit" in text
    assert tasks(erp)[0].is_open


def test_the_command_needs_a_database(monkeypatch, capsys):
    monkeypatch.delenv("ERP_DATABASE_URL", raising=False)

    assert main(["--dry-run"]) == 2
    assert "ERP_DATABASE_URL" in capsys.readouterr().err


def test_the_command_runs_dry_on_a_database_file(tmp_path, monkeypatch, capsys):
    url = f"sqlite+pysqlite:///{(tmp_path / 'copy.db').as_posix()}"
    engine = create_engine(url)
    create_schema(engine)
    engine.dispose()
    monkeypatch.setenv("ERP_DATABASE_URL", url)

    assert main(["--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Закроет арбитр: 0"]
