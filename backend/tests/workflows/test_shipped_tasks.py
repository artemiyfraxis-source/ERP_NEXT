"""Задание закрывается по отгрузке (владелец 03.12.2026): КБ уехала целиком → её «Запущено» задания «Выполнено»
с основанием «отгрузка», моментом отгрузки и тем, кто отгрузил; дозапись уже отгруженного — проверка и запись."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from app.main import app
from app.modules.production.domain import (
    FinishBasis, ProductionOperation, ProductionStatus, ProductionTask,
)
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.shipping.application import GOODS_SHIPPED_OUT_TOPIC, shipped_moment
from app.modules.shipping.domain import FinishedGood, GoodMove, GoodsState, MoveKind
from app.shared.clock import MOSCOW, moscow_now
from app.shared.events import OutboxMessage
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyOutboxRepository
from app.workflows.shipped_tasks import (
    backfill, covering_move, dispatch_next_goods_shipped_out, format_rows, goods_shipped_out_pending, shipped_out,
)
from tests.shipping.test_project_ship import PDF, PROJECT, _body, _card, _decide, _ship, env  # noqa: F401 — фикстура

SHIPPED_AT = datetime(2026, 9, 22, 9, 0)  # часы фикстуры `env`
LAUNCHED = SHIPPED_AT - timedelta(days=30)


# --- правило ------------------------------------------------------------------------------------------------------


def _good(ordered, sent) -> FinishedGood:
    return FinishedGood(id=uuid4(), version=1, project=PROJECT, item_index="КБ1", customer="", article="", name="Жгут",
                        ordered=Decimal(ordered), unit="шт", accepted=Decimal(sent), shipped=Decimal(sent),
                        sent=Decimal(sent))


def _move(good, kind, quantity, at, frm=GoodsState.PACKED, to=GoodsState.SHIPPED, actor="Кладовщик") -> GoodMove:
    return GoodMove(id=uuid4(), finished_good_id=good.id, project_key=PROJECT, item_index="КБ1", kind=kind,
                    quantity=Decimal(quantity), from_state=frm, to_state=to, actor=actor, occurred_at=at,
                    reason="откат" if kind in (MoveKind.CORRECTION, MoveKind.REASSIGN) else "")


def test_kb_is_covered_only_when_everything_ordered_has_left_the_plant():
    assert shipped_out([_good(10, 10)]) and shipped_out([_good(10, 12)])  # целиком и сверх заказа
    assert not shipped_out([_good(10, 9)])  # частично
    assert not shipped_out([_good(0, 5)])  # заказ неизвестен
    assert shipped_out([_good(4, 4), _good(6, 6)]) and not shipped_out([_good(4, 4), _good(6, 0)])  # строки одной КБ


def test_covering_move_is_the_shipment_after_which_the_kb_stayed_shipped_out():
    good = _good(10, 12)
    first = _move(good, MoveKind.SHIP, 4, SHIPPED_AT)
    whole = _move(good, MoveKind.SHIP, 6, SHIPPED_AT + timedelta(days=1), actor="Иванов")
    extra = _move(good, MoveKind.SHIP, 2, SHIPPED_AT + timedelta(days=2))
    assert covering_move([good], [extra, whole, first]) == whole  # сверх заказа момент не сдвигает


def test_covering_move_after_a_rollback_is_the_reshipment():
    good = _good(10, 10)
    whole = _move(good, MoveKind.SHIP, 10, SHIPPED_AT)
    rolled_back = _move(good, MoveKind.CORRECTION, 10, SHIPPED_AT + timedelta(days=1), frm=GoodsState.SHIPPED,
                        to=GoodsState.PACKED)
    again = _move(good, MoveKind.SHIP, 10, SHIPPED_AT + timedelta(days=2), actor="Петров")
    assert covering_move([good], [again, rolled_back, whole]) == again
    assert covering_move([_good(10, 9)], [whole]) is None


def test_covering_move_counts_a_position_correction_both_ways():
    """Исправление позиции (0272) двигает уехавшие штуки без отгрузки: ушли на другую КБ — покрытия больше нет, пока не
    отгрузят снова; пришли с другой — покрывает оно."""
    good = _good(10, 10)
    whole = _move(good, MoveKind.SHIP, 10, SHIPPED_AT)
    away = _move(good, MoveKind.REASSIGN, 4, SHIPPED_AT + timedelta(days=1), frm=GoodsState.SHIPPED, to=GoodsState.PACKED)
    again = _move(good, MoveKind.SHIP, 4, SHIPPED_AT + timedelta(days=2), actor="Петров")
    assert covering_move([good], [again, away, whole]) == again
    came = _move(good, MoveKind.REASSIGN, 10, SHIPPED_AT + timedelta(days=1), actor="Руководитель")
    assert covering_move([good], [came]) == came


# --- отгрузка → сообщение → задания -------------------------------------------------------------------------------


def _uow(sessions):
    return lambda: SqlAlchemyProductionUnitOfWork(sessions)


def _operation() -> ProductionOperation:
    return ProductionOperation(id=uuid4(), position=1, code="OP-01", stage="Сборка", description="",
                               seconds_per_unit=Decimal(60), setup_seconds=Decimal(0), norm_seconds=60)


def _launch(sessions, number, *, item="КБ1", quantity=6, created_at=LAUNCHED, status=ProductionStatus.RUNNING) -> UUID:
    task = ProductionTask.create(
        number=number, source_idempotency_key=f"key-{number}", source_fingerprint="fp", project=PROJECT, item=item,
        name="Жгут", quantity=quantity, fulfillment_request_id=None, deadline=None, launched_by="Мастер",
        operations=(_operation(),), created_at=created_at,
    )
    if status is ProductionStatus.CANCELLED:
        task = task.set_cancelled(True)
    if status is ProductionStatus.DONE:
        task = task.complete(Decimal(quantity), Decimal(quantity), basis=FinishBasis.STAGES, at=LAUNCHED, by="Мастер")
    with _uow(sessions)() as uow:
        uow.production.add(task)
        uow.commit()
    return task.id


def _task(sessions, task_id) -> ProductionTask:
    with _uow(sessions)() as uow:
        return uow.production.get(task_id)


def _stock(client, item="КБ1", ordered="6", accepted="6") -> dict:
    good = client.post("/api/shipping/goods", json={
        "project": PROJECT, "item_index": item, "customer": "Заказчик", "name": "Жгут " + item,
        "ordered": ordered, "unit": "шт",
    }).json()["good"]
    accepted = client.post(f"/api/shipping/goods/{good['id']}/accept", json={
        "confirm_beyond_tasks": True, "version": good["version"], "quantity": accepted,
    })
    assert accepted.status_code == 200, accepted.text
    return accepted.json()["good"]


def _current(client, good) -> dict:
    return next(row for row in client.get("/api/shipping/goods").json()["goods"] if row["id"] == good["id"])


def _ship_now(client, card, lines, key, *, at=SHIPPED_AT) -> dict:
    app.dependency_overrides[moscow_now] = lambda: at
    response = _ship(client, _body([(_current(client, good), quantity) for good, quantity in lines],
                                   addressee_version=card["version"], ship=True,
                                   documents={"upd_number": key, "upd_date": at.date().isoformat()},
                                   upd_file={"file_name": "upd.pdf", "content_type": "application/pdf",
                                             "content_base64": PDF}), key=key)
    assert response.status_code == 200, response.text
    assert response.json()["shipped"] is True
    return response.json()["shipment"]


def _messages(sessions) -> list[OutboxMessageRow]:
    with sessions() as session:
        return list(session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC)))


def _drain(sessions) -> list[tuple[str, ...]]:
    outcomes = []
    while (outcome := dispatch_next_goods_shipped_out(SHIPPED_AT + timedelta(minutes=5), _uow(sessions))) is not None:
        outcomes.append(outcome.closed)
    return outcomes


def _closure(task: ProductionTask):
    return task.status, task.finish_basis, task.finished_at, task.finished_by


def test_whole_shipment_closes_the_running_tasks_of_the_kb_and_nothing_else(env):
    client, sessions = env
    running = _launch(sessions, "ПЗ-0001")
    second = _launch(sessions, "ПЗ-0002", quantity=2)  # второе задание той же КБ — тоже покрыто отгрузкой КБ
    done = _launch(sessions, "ПЗ-0003", status=ProductionStatus.DONE)
    cancelled = _launch(sessions, "ПЗ-0004", status=ProductionStatus.CANCELLED)
    other = _launch(sessions, "ПЗ-0005", item="КБ2")
    later = _launch(sessions, "ПЗ-0006", created_at=SHIPPED_AT + timedelta(hours=1))  # переделка после отгрузки
    good, _ = _stock(client), _stock(client, "КБ2", ordered="5", accepted="5")
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    before = {task_id: _task(sessions, task_id) for task_id in (done, cancelled, other, later)}

    shipment = _ship_now(client, card, [(good, "6")], "s-1")

    assert len(_messages(sessions)) == 1
    assert _task(sessions, running).status is ProductionStatus.RUNNING  # закрывает очередь, не сама отгрузка
    assert _drain(sessions) == [("ПЗ-0001", "ПЗ-0002")]
    for task_id in (running, second):
        assert _closure(_task(sessions, task_id)) == (
            ProductionStatus.DONE, FinishBasis.SHIPMENT, SHIPPED_AT, "Администратор")
    for task_id, task in before.items():
        assert _task(sessions, task_id) == task  # «Выполнено», «Отменено», другая КБ и поздний запуск не тронуты
    with sessions() as session:
        events = [row for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == running, AuditEventRow.event_type == "production.done"))]
    assert [(event.details["basis"], event.details["shipment_id"], event.actor_name) for event in events] == [
        ("shipment", shipment["id"], "Администратор")]
    assert all(row.published_at is not None for row in _messages(sessions))


def test_partial_shipment_closes_nothing_and_the_completing_one_gives_its_moment(env):
    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    good = _stock(client)
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)

    _ship_now(client, card, [(good, "4")], "s-1")

    assert _messages(sessions) == [] and _drain(sessions) == []
    assert _task(sessions, task_id).status is ProductionStatus.RUNNING

    completed_at = SHIPPED_AT + timedelta(days=3)
    _ship_now(client, card, [(good, "2")], "s-2", at=completed_at)

    assert _drain(sessions) == [("ПЗ-0001",)]
    assert _closure(_task(sessions, task_id)) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, completed_at, "Администратор")


def test_a_repeated_or_late_message_changes_nothing(env):
    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    good = _stock(client)
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    _ship_now(client, card, [(good, "6")], "s-1")
    assert _drain(sessions) == [("ПЗ-0001",)]
    closed = _task(sessions, task_id)

    # Тот же факт ещё раз (повтор доставки): задание уже «Выполнено» — ни версии, ни момента, ни нового события.
    payload = dict(_messages(sessions)[0].payload)
    with sessions() as session:
        SqlAlchemyOutboxRepository(session).add(OutboxMessage(
            id=uuid4(), topic=GOODS_SHIPPED_OUT_TOPIC, idempotency_key="again", created_at=SHIPPED_AT,
            payload={**payload, "shipped_at": (SHIPPED_AT + timedelta(days=9)).isoformat(), "actor_name": "Другой"}))
        session.commit()

    assert _drain(sessions) == [()]
    assert _task(sessions, task_id) == closed
    with sessions() as session:
        done_events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == task_id, AuditEventRow.event_type == "production.done")).all()
    assert len(done_events) == 1


def test_broken_message_is_quarantined_without_closing(env):
    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    with sessions() as session:
        SqlAlchemyOutboxRepository(session).add(OutboxMessage(
            id=uuid4(), topic=GOODS_SHIPPED_OUT_TOPIC, idempotency_key="broken", created_at=SHIPPED_AT,
            payload={"project": PROJECT, "item_index": "КБ1"}))
        session.commit()

    try:
        dispatch_next_goods_shipped_out(SHIPPED_AT, _uow(sessions))
    except RuntimeError as error:
        assert "actor_name" in str(error) or "shipped_at" in str(error)
    else:
        raise AssertionError("испорченное сообщение должно уйти в карантин")
    assert _messages(sessions)[0].dead_lettered_at is not None
    assert _task(sessions, task_id).status is ProductionStatus.RUNNING


# --- уже отгруженное: проверка и запись ---------------------------------------------------------------------------


def test_backfill_lists_covered_tasks_by_default_and_closes_them_only_with_apply(env):
    client, sessions = env
    covered = _launch(sessions, "ПЗ-0001")
    partial = _launch(sessions, "ПЗ-0002", item="КБ2")
    later = _launch(sessions, "ПЗ-0003", created_at=SHIPPED_AT + timedelta(days=1))
    done = _launch(sessions, "ПЗ-0004", status=ProductionStatus.DONE)
    good, second = _stock(client), _stock(client, "КБ2", ordered="5", accepted="5")
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    shipment = _ship_now(client, card, [(good, "6"), (second, "3")], "s-1")
    with sessions() as session:  # отгружено до этой правки: сообщений нет
        for row in session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC)):
            session.delete(row)
        session.commit()
    untouched = _task(sessions, done)

    rows = backfill(_uow(sessions), SHIPPED_AT + timedelta(days=60), apply=False)

    by_number = {row.number: row for row in rows}
    assert set(by_number) == {"ПЗ-0001", "ПЗ-0002", "ПЗ-0003"}  # только «Запущено»
    first = by_number["ПЗ-0001"]
    assert (first.closes, first.at, first.by, first.shipment) == (True, SHIPPED_AT, "Администратор", shipment["number"])
    assert by_number["ПЗ-0002"].reason == "КБ отгружена не целиком: 3 из 5"
    assert by_number["ПЗ-0003"].reason == "задание запущено уже после отгрузки КБ"
    assert _task(sessions, covered).status is ProductionStatus.RUNNING  # проверка ничего не пишет
    text = format_rows(rows, applied=False)
    assert "закрыть: ПЗ-0001" in text and "остаётся: ПЗ-0002" in text and "--apply" in text

    applied = backfill(_uow(sessions), SHIPPED_AT + timedelta(days=60), apply=True)

    assert [row.number for row in applied if row.closes] == ["ПЗ-0001"]
    assert _closure(_task(sessions, covered)) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, SHIPPED_AT, "Администратор")
    assert _task(sessions, partial).status is ProductionStatus.RUNNING
    assert _task(sessions, later).status is ProductionStatus.RUNNING
    assert _task(sessions, done) == untouched
    with sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == covered, AuditEventRow.event_type == "production.done")).one()
    assert (event.details["basis"], event.details["backfill"]) == ("shipment", True)
    # Второй прогон: закрытое уже не «Запущено» — в списке его нет.
    assert "ПЗ-0001" not in {row.number for row in backfill(_uow(sessions), SHIPPED_AT, apply=False)}


# --- дата отгрузки, введённая задним числом -------------------------------------------------------------------------


BACKDATED = date(2026, 9, 15)
BACKDATED_AT = datetime(2026, 9, 15, 9, 0)  # введённая дата, время записи


def test_shipped_moment_is_the_entered_date_with_the_recording_time():
    recorded = datetime(2026, 9, 22, 9, 30, tzinfo=MOSCOW)
    assert shipped_moment(None, recorded) == recorded
    assert shipped_moment(date(2026, 9, 22), recorded) == recorded
    assert shipped_moment(date(2026, 9, 15), recorded) == datetime(2026, 9, 15, 9, 30, tzinfo=MOSCOW)


def _ship_backdated(client, sessions) -> dict:
    good = _stock(client)
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    app.dependency_overrides[moscow_now] = lambda: SHIPPED_AT
    packed = _ship(client, _body([(_current(client, good), "6")], addressee_version=card["version"]), key="p-1")
    assert packed.status_code == 200, packed.text
    shipment = packed.json()["shipment"]
    # «Отгрузить без данных» с фактической датой отгрузки — неделей раньше записи.
    shipped = client.post(f"/api/shipping/shipments/{shipment['id']}/ship", json={
        "version": shipment["version"], "missing_reason": "уехало без отметки", "ship_date": BACKDATED.isoformat(),
    })
    assert shipped.status_code == 200, shipped.text
    assert shipped.json()["shipment"]["shipped_at"] == BACKDATED.isoformat()
    return shipped.json()["shipment"]


def test_backdated_shipment_closes_the_task_on_the_entered_date(env):
    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    _ship_backdated(client, sessions)

    assert _drain(sessions) == [("ПЗ-0001",)]
    assert _closure(_task(sessions, task_id)) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, BACKDATED_AT, "Администратор")


def test_backfill_takes_the_entered_shipment_date_too(env):
    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    shipment = _ship_backdated(client, sessions)
    with sessions() as session:
        for row in session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == GOODS_SHIPPED_OUT_TOPIC)):
            session.delete(row)
        session.commit()

    rows = backfill(_uow(sessions), SHIPPED_AT + timedelta(days=60), apply=True)

    assert [(row.number, row.at, row.shipment) for row in rows if row.closes] == [
        ("ПЗ-0001", BACKDATED_AT, shipment["number"])]
    assert _closure(_task(sessions, task_id)) == (ProductionStatus.DONE, FinishBasis.SHIPMENT, BACKDATED_AT, "Администратор")


# --- ревью #1167 ----------------------------------------------------------------------------------------------------


def test_an_idle_poll_opens_no_unit_of_work_and_takes_no_resources_lock(env):
    _client, sessions = env

    def locked_uow():
        raise AssertionError("пустой опрос не должен открывать единицу работы с замком ресурсов")

    assert goods_shipped_out_pending(sessions, SHIPPED_AT) is False
    assert dispatch_next_goods_shipped_out(
        SHIPPED_AT, locked_uow, pending=lambda: goods_shipped_out_pending(sessions, SHIPPED_AT)) is None


def test_resources_busy_is_retried_without_counting_an_attempt(env, monkeypatch):
    from app import outbox_worker
    from app.modules.production.resource_claims import ResourcesBusy

    _client, sessions = env
    with sessions() as session:
        SqlAlchemyOutboxRepository(session).add(OutboxMessage(
            id=uuid4(), topic=GOODS_SHIPPED_OUT_TOPIC, idempotency_key="busy", created_at=SHIPPED_AT,
            payload={"project": PROJECT, "item_index": "КБ1"}))
        session.commit()
    assert goods_shipped_out_pending(sessions, moscow_now()) is True

    def busy(sessions):
        raise ResourcesBusy("замок ресурсов занят")

    monkeypatch.setattr(outbox_worker, "_goods_shipped_out", busy)
    outbox_worker.dispatch_available(sessions)

    (message,) = _messages(sessions)
    assert (message.attempt_count, message.dead_lettered_at, message.published_at) == (0, None, None)


def test_backfill_apply_skips_a_task_closed_before_its_lock(env, monkeypatch):
    """Обработчик очереди закрыл задание между первым чтением и замком: досписание его не трогает, второго
    события «Выполнено» нет."""
    from sqlalchemy import update

    from app.modules.production.infrastructure import ProductionTaskRow, SqlAlchemyProductionRepository

    client, sessions = env
    task_id = _launch(sessions, "ПЗ-0001")
    good = _stock(client)
    card = _card(client, shipping_point="Москва", upd_type="БУМАГА")
    _decide(client)
    _ship_now(client, card, [(good, "6")], "s-1")
    assert _drain(sessions) == [("ПЗ-0001",)]
    closed = _task(sessions, task_id)
    with sessions() as session:  # то же задание снова «Запущено» в памяти первого чтения досписания
        session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == task_id).values(
            status="Запущено", finished_at=None, finished_by=None, finish_basis=None))
        session.commit()
    original = SqlAlchemyProductionRepository.lock_projects

    def closed_meanwhile(self, *args, **kwargs):
        # Первое чтение уже прошло; обработчик успел закрыть задание до замка досписания.
        self.session.execute(update(ProductionTaskRow).where(ProductionTaskRow.id == task_id).values(
            status="Выполнено", finished_at=closed.finished_at, finished_by=closed.finished_by,
            finish_basis="shipment", version=closed.version))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(SqlAlchemyProductionRepository, "lock_projects", closed_meanwhile)
    rows = backfill(_uow(sessions), SHIPPED_AT + timedelta(days=60), apply=True)

    assert [row.number for row in rows if row.closes] == []
    assert _task(sessions, task_id).version == closed.version
    with sessions() as session:
        done_events = session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == task_id, AuditEventRow.event_type == "production.done")).all()
    assert len(done_events) == 1
