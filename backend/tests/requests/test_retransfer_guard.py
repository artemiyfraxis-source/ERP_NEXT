"""RQ-03 (walk 21.12.2026): «Повторно в закупку» never sends to purchasing what a live procurement line already holds.

The whole stack: the request use cases, the Procurement consumer that turns a transfer into a line, and the read port
the HTTP API passes (`ProcurementLineStageLookup.covers_for`).
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.procurement.application import dispatch_next_procurement_requested
from app.modules.procurement.domain import split_by_quantity, split_line
from app.modules.procurement.infrastructure import ProcurementLineRow, SqlAlchemyProcurementUnitOfWork
from app.modules.requests.application import (
    CreateRequestsCommand,
    HandoffRequestsCommand,
    create_requests,
    handoff_requests,
)
from app.modules.requests.domain import RequestDraft, ValidationError
from app.modules.requests.infrastructure import RequestRow, SqlAlchemyUnitOfWork
from app.modules.requests.retransfer import OTHER, PART, TRANSFER, PendingTransfer, ProcurementCover, plan_retransfer
from app.shared.persistence import AuditEventRow, OutboxMessageRow, create_schema
from app.workflows.procurement_stage import ProcurementLineStageLookup
from tests.factories import Actor

BUYER = Actor(name="Петров", department="Закупки")
INITIATOR = Actor(name="Орлова", department="Инженеры")
DAY = datetime(2026, 12, 21, 10, 0)


class Stand:
    def __init__(self, url: str = "sqlite+pysqlite:///:memory:"):
        kwargs = {"connect_args": {"check_same_thread": False}}
        if url.endswith(":memory:"):
            kwargs["poolclass"] = StaticPool
        self.engine = create_engine(url, **kwargs)
        create_schema(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)
        self.lookup = ProcurementLineStageLookup(self.procurement_uow)

    def request_uow(self):
        return SqlAlchemyUnitOfWork(self.sessions)

    def procurement_uow(self):
        return SqlAlchemyProcurementUnitOfWork(self.sessions)

    def create(self, quantity="200", unit="м", key=None):
        (request,) = create_requests(
            CreateRequestsCommand(
                creation_key=key or f"create:{uuid4()}",
                drafts=(RequestDraft(
                    purpose="RND", delivery_point="г. Москва, ул. 6-я Радиальная, д. 17",
                    name="Провод МГТФ 0.35 мм² белый", item_type="Провод", quantity=Decimal(quantity), unit=unit,
                    quality_document="Нет", procurement_deadline=date(2026, 12, 28), planned_date=date(2027, 1, 10),
                    price=Decimal("10.00"), price_with_vat=Decimal("12.00"),
                ),),
                actor=INITIATOR,
                now=DAY,
            ),
            self.request_uow(),
        )
        return request

    def handoff(self, request, *, retransfer=False, covers=True, now=DAY):
        return handoff_requests(
            HandoffRequestsCommand(request_ids=(request.id,), actor=BUYER, now=now, retransfer=retransfer),
            self.request_uow(),
            self.lookup if covers else None,
        )

    def drain(self, now=DAY):
        lines = []
        while (line := dispatch_next_procurement_requested(now, self.procurement_uow())) is not None:
            lines.append(line)
        return lines

    def lines(self, request):
        with self.sessions() as session:
            rows = session.scalars(select(ProcurementLineRow).where(
                ProcurementLineRow.source_request_id == request.id).order_by(ProcurementLineRow.created_at))
            return [(row.status, row.calculated_quantity, row.revision) for row in rows]

    def set_status(self, line_id, status, **values):
        with self.sessions() as session:
            session.execute(update(ProcurementLineRow).where(ProcurementLineRow.id == line_id)
                            .values(status=status, **values))
            session.commit()

    def messages(self):
        with self.sessions() as session:
            return session.scalar(select(func.count()).select_from(OutboxMessageRow).where(
                OutboxMessageRow.topic == "procurement.requested"))

    def version(self, request):
        with self.sessions() as session:
            return session.get(RequestRow, request.id).version


@pytest.fixture()
def stand():
    value = Stand()
    yield value
    value.engine.dispose()


def handed_off(stand, **kwargs):
    request = stand.create(**kwargs)
    stand.handoff(request)
    (line,) = stand.drain()
    return request, line


@pytest.mark.parametrize("status", [
    "В работе", "Готов к запросу", "Жду счет", "В оплату", "В пути", "Карантин", "Готово", "Согласование",
])
def test_a_live_line_of_the_whole_quantity_refuses_the_repeat_and_names_its_stage(stand, status):
    request, line = handed_off(stand)
    stand.set_status(line.id, status)
    messages, version = stand.messages(), stand.version(request)

    with pytest.raises(ValidationError, match=f"«{status}» 200 м"):
        stand.handoff(request, retransfer=True)

    assert stand.messages() == messages and stand.version(request) == version
    assert len(stand.lines(request)) == 1


def test_the_walk_case_received_wire_is_never_bought_again_however_often_it_is_pressed(stand):
    request, line = handed_off(stand)
    stand.set_status(line.id, "Готово", paid_at=DAY)
    for _ in range(3):
        with pytest.raises(ValidationError, match="уже в закупке"):
            stand.handoff(request, retransfer=True)
    assert stand.lines(request) == [("Готово", Decimal("200"), "A")]


def test_a_cancelled_order_returns_its_quantity_and_the_repeat_sends_it_once(stand):
    request, line = handed_off(stand)
    stand.set_status(line.id, "Отменено")

    stand.handoff(request, retransfer=True)
    with pytest.raises(ValidationError, match="ещё не дошла до закупки"):  # second click before the consumer ran
        stand.handoff(request, retransfer=True)
    (again,) = stand.drain()
    with pytest.raises(ValidationError, match="«В работе» 200 м"):  # and after: the new line covers it
        stand.handoff(request, retransfer=True)

    assert again.calculated_quantity == Decimal("200") and again.revision == "B"
    assert stand.lines(request) == [("Отменено", Decimal("200"), "A"), ("В работе", Decimal("200"), "B")]


def test_partial_quantities_only_the_cancelled_part_goes_again(stand):
    request, line = handed_off(stand)
    with stand.procurement_uow() as uow:
        stored = uow.procurement.get(line.id)
        kept, part = split_by_quantity(
            stored, Decimal("50"), uow.procurement.legacy_ids_with_prefix("SM-"), DAY.date(), DAY, BUYER)
        uow.procurement.add(kept)
        uow.procurement.add(part)
        uow.commit()
    stand.set_status(line.id, "Отменено")  # 150 m cancelled, the 50 m part paid and on its way
    stand.set_status(part.id, "В пути", paid_at=DAY)

    stand.handoff(request, retransfer=True)
    (again,) = stand.drain()
    with pytest.raises(ValidationError, match="«В пути» 50 м, «В работе» 150 м"):
        stand.handoff(request, retransfer=True)

    assert again.calculated_quantity == Decimal("150")
    assert again.calculated_sum == Decimal("1800.00")  # the sum follows the quantity sent
    live = [quantity for status, quantity, _ in stand.lines(request) if status != "Отменено"]
    assert sum(live) == Decimal("200")


def test_supplier_copies_each_hold_the_whole_quantity_so_any_live_copy_refuses(stand):
    request, line = handed_off(stand)
    with stand.procurement_uow() as uow:
        (copy,) = split_line(uow.procurement.get(line.id), 1, uow.procurement.legacy_ids_with_prefix("SM-"),
                             DAY.date(), DAY, BUYER)
        uow.procurement.add(copy)
        uow.commit()
    stand.set_status(line.id, "Отменено")

    with pytest.raises(ValidationError, match="уже в закупке"):
        stand.handoff(request, retransfer=True)


def test_without_the_procurement_port_the_use_case_keeps_its_old_contract(stand):
    """Direct callers (tests of other modules) pass no port; the HTTP API always passes one (see test_write_api)."""
    request, line = handed_off(stand)
    stand.set_status(line.id, "Готово")
    stand.handoff(request, retransfer=True, covers=False)
    assert stand.messages() == 2


def cover(status="В работе", quantity="200", unit="м", kind=TRANSFER):
    return ProcurementCover(status=status, quantity=Decimal(quantity), unit=unit, kind=kind)


@pytest.mark.parametrize(("covers", "expected"), [
    ([], Decimal("200")),  # a transfer that never became a line (and is not queued)
    ([cover("Отменено")], Decimal("200")),
    ([cover("Отменено", "150"), cover("В работе", "50", kind=PART)], Decimal("150")),
    ([cover("Отменено", "150"), cover("Отменено", "50", kind=PART)], Decimal("200")),
    ([cover("Готово", "120"), cover("Отменено", "80", kind=PART)], Decimal("80")),
    ([cover("В работе", "200")], Decimal("0")),
    ([cover("В работе", "250")], Decimal("0")),  # more than asked is covered too
    ([cover("Отменено"), cover("Согласование", "20", kind=OTHER)], Decimal("0")),  # a backorder: whole
    ([cover("В работе", "1", unit="шт")], Decimal("0")),  # another unit: whole
    ([cover("В работе", "50", unit="М.")], Decimal("150")),  # the same unit spelled otherwise
])
def test_plan_counts_live_parts_and_errs_towards_not_buying(stand, covers, expected):
    request = stand.create()
    plan = plan_retransfer(request, covers)
    assert plan.quantity == expected
    assert (plan.reason is None) == (expected > 0)


def test_a_queued_transfer_refuses_the_repeat_saying_since_when_and_what_to_do(stand):
    request = stand.create()
    reason = plan_retransfer(request, [], [PendingTransfer(datetime(2026, 12, 21, 12, 40))]).reason
    assert reason.startswith(f"Заявка {request.legacy_id} ещё не дошла до закупки: передача в очереди с 21.12 12:40")
    assert "Если не ушла за 10 минут, откройте «Системный журнал» → «Фоновые процессы»" in reason


def test_a_dead_lettered_transfer_is_failed_not_queued_and_the_repeat_needs_confirmation(stand):
    request = stand.create()
    stand.handoff(request)  # the transfer never becomes a line: the outbox gives up on it
    with stand.sessions() as session:
        session.execute(update(OutboxMessageRow).values(dead_lettered_at=DAY, attempt_count=5, last_error="сбой"))
        session.commit()
    plan = plan_retransfer(request, [], [PendingTransfer(DAY, dead=True)])
    assert plan.reason is None and plan.quantity == Decimal("200") and "не дошла до закупки" in plan.failed

    with pytest.raises(ValidationError, match="Подтвердите повтор"):
        stand.handoff(request, retransfer=True)
    assert stand.messages() == 1
    handoff_requests(
        HandoffRequestsCommand(request_ids=(request.id,), actor=BUYER, now=DAY, retransfer=True, replace_failed=True),
        stand.request_uow(), stand.lookup,
    )
    with stand.sessions() as session:
        rows = session.scalars(select(OutboxMessageRow).order_by(OutboxMessageRow.idempotency_key)).all()
    assert [(row.idempotency_key.rsplit(":", 1)[1], row.published_at is not None) for row in rows] == [
        ("v2", True), ("v3", False)]  # the dead one is closed: «повторить» in the journal cannot buy it twice
    assert "закрыто: заявка передана в закупку повторно" in rows[0].last_error
    (line,) = stand.drain()
    assert line.calculated_quantity == Decimal("200")
    with pytest.raises(ValidationError, match="«В работе» 200 м"):
        stand.handoff(request, retransfer=True)


def _dead_lettered(stand):
    request = stand.create()
    stand.handoff(request)
    with stand.sessions() as session:
        session.execute(update(OutboxMessageRow).values(dead_lettered_at=DAY, attempt_count=5, last_error="сбой"))
        session.commit()
    return request


def confirmed(stand, request):
    return handoff_requests(
        HandoffRequestsCommand(request_ids=(request.id,), actor=BUYER, now=DAY, retransfer=True, replace_failed=True),
        stand.request_uow(), stand.lookup,
    )


def test_the_replacement_of_a_failed_transfer_is_journalled_with_the_message_and_who(stand):
    request = _dead_lettered(stand)
    with stand.sessions() as session:
        dead_id = session.scalars(select(OutboxMessageRow.id)).one()
    confirmed(stand, request)
    with stand.sessions() as session:
        event = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "request.failed_transfer_replaced")).one()
    assert event.aggregate_id == request.id and event.actor_name == BUYER.name
    assert event.details == {"legacy_id": request.legacy_id, "outbox_message_id": str(dead_id)}


def test_a_failed_transfer_requeued_from_the_journal_meanwhile_refuses_the_repeat(tmp_path, monkeypatch):
    """The plan saw a dead letter; «повторить» in «Системный журнал» put it back into the queue before the close: both
    would reach purchasing — the repeat is refused and nothing is written."""
    from app.modules.operations.infrastructure import SqlAlchemyOperationsRepository
    from app.modules.requests.infrastructure import SqlAlchemyRequestRepository

    stand = Stand(f"sqlite+pysqlite:///{(tmp_path / 'race.db').as_posix()}")
    try:
        request = _dead_lettered(stand)
        original = SqlAlchemyRequestRepository.close_failed_transfers

        def requeued_first(self, request_id, now):
            with stand.sessions() as other:  # another connection: the journal's «повторить» commits first
                message_id = other.scalars(select(OutboxMessageRow.id)).one()
                SqlAlchemyOperationsRepository(other).requeue_dead_letter(message_id, DAY)
                other.commit()
            return original(self, request_id, now)

        monkeypatch.setattr(SqlAlchemyRequestRepository, "close_failed_transfers", requeued_first)
        version = stand.version(request)
        with pytest.raises(ValidationError, match="Передача изменилась — обновите заявку и повторите"):
            confirmed(stand, request)
        assert stand.messages() == 1 and stand.version(request) == version
        with stand.sessions() as session:
            row = session.scalars(select(OutboxMessageRow)).one()
            assert row.published_at is None and row.dead_lettered_at is None  # back in the queue, not closed
            assert session.scalar(select(func.count()).select_from(AuditEventRow).where(
                AuditEventRow.event_type == "request.failed_transfer_replaced")) == 0
    finally:
        stand.engine.dispose()


def test_a_reorder_of_an_old_bad_request_says_what_it_changed():
    from dataclasses import replace

    from app.modules.requests.application import _reorder_draft

    request = Stand().create()
    old = replace(request, planned_date=date(2026, 12, 1), procurement_deadline=date(2026, 12, 10),
                  price=Decimal("-5.00"))
    draft = _reorder_draft(old, {"quantity": "50", "unit": "м", "legacy_id": "SM-20261210-01-Д"})
    assert draft.planned_date == date(2026, 12, 10) and draft.price is None and draft.price_with_vat == Decimal("12.00")
    assert draft.comment == ("Отмена дозавоза SM-20261210-01-Д: новый поставщик "
                             "План. дата 01.12.2026 была раньше срока закупки — поставлен срок. "
                             "Цена прежней заявки -5.00 отрицательная — не перенесена.")

