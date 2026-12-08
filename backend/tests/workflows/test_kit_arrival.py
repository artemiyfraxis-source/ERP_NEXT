"""«Ждёт поставки»: когда придёт недостающая позиция КБ — по проекту и артикулу среди открытых строк закупки."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.modules.fulfillment.domain import FulfillmentLine, FulfillmentRequest, FulfillmentStatus
from app.modules.procurement.domain import ProcurementLine, ProcurementStatus
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.shared.persistence import create_schema
from app.workflows.kit_arrival import KitArrival, arrivals_for_requests

PROJECT = "728К.2"
ARTICLE = "SHF-001T-0.8BS"
NOW = datetime(2026, 12, 8, 10, 0)


def purchase(*, project: str | None = PROJECT, article: str | None = ARTICLE, status=ProcurementStatus.IN_TRANSIT,
             expected: date | None = None, planned: date = date(2026, 12, 30), order: str | None = None,
             invoice: str | None = None, created: datetime = NOW) -> ProcurementLine:
    return ProcurementLine(
        id=uuid4(), source_event_id=uuid4(), source_idempotency_key=f"k-{uuid4()}", source_request_id=uuid4(),
        legacy_id=f"L-{uuid4().hex[:8]}", revision="A", status=status, version=1, created_at=created,
        request_date=date(2026, 12, 1), initiator="Иванов", department="КБ", task_type="Закупка",
        designation=f"{project or 'Прочее'}.001", project_reference=project, priority="Обычный", delivery_point="Склад",
        planned_date=planned, link=None, item_type="Комплектующие", design_article=article, category="Разъёмы",
        calculated_name="Контакт", calculated_quantity=Decimal("10"), calculated_unit="шт", quality_document="Нет",
        calculated_price=None, calculated_price_with_vat=None, calculated_sum=None,
        expected_arrival=expected, order_number=order, invoice_number=invoice,
    )


def request(*lines: FulfillmentLine, purpose: str = f"{PROJECT} · КБ1 · Жгут", status=FulfillmentStatus.NEW):
    base = FulfillmentRequest.create(
        number="ЗК-1", source_idempotency_key=f"k-{uuid4()}", source_fingerprint="fp", requester="Мастер",
        purpose=purpose, deadline=date(2026, 12, 20), lines=(need(),), created_at=NOW,
    )
    return replace(base, lines=tuple(lines), status=status)


def need(article: str = ARTICLE, *, quantity: str = "10", absent: bool = False) -> FulfillmentLine:
    line = FulfillmentLine.create(article=article, name="Контакт", unit="шт", requirement=Decimal(quantity))
    return replace(line, absent_at=NOW) if absent else line


@pytest.fixture()
def erp():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)

    def store(*lines: ProcurementLine) -> None:
        with factory() as uow:
            for line in lines:
                uow.procurement.add(line)
            uow.commit()

    yield factory, store
    engine.dispose()


TODAY = date(2026, 12, 8)


def arrival_of(factory, req, line) -> KitArrival | None:
    return arrivals_for_requests([req], factory, TODAY)[line.id]


def test_match_by_project_and_article_ignoring_case_and_spaces(erp):
    factory, store = erp
    store(purchase(project="728 К.2", article="  shf-001t-0.8bs ", expected=date(2026, 12, 15), order="ЗК-7"))
    line = need("SHF-001T-0.8BS", absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 12, 15), "expected", "ЗК-7")


def test_earliest_expected_date_wins_and_source_follows_it(erp):
    factory, store = erp
    store(
        purchase(expected=date(2026, 12, 20), order="ЗК-LATE"),
        purchase(expected=date(2026, 12, 12), order=None, invoice="СЧ-5"),
        purchase(expected=None, planned=date(2026, 12, 9), order="ЗК-PLAN"),
    )
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 12, 12), "expected", "СЧ-5")


def test_planned_date_is_the_fallback_marked_as_plan(erp):
    factory, store = erp
    store(
        purchase(status=ProcurementStatus.IN_WORK, planned=date(2026, 12, 28)),
        purchase(status=ProcurementStatus.NEW, planned=date(2026, 12, 22), order="ЗК-9"),
    )
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 12, 22), "planned", "ЗК-9")


def test_received_cancelled_and_quarantined_lines_are_ignored(erp):
    factory, store = erp
    store(
        purchase(status=ProcurementStatus.DONE, expected=date(2026, 12, 10)),
        purchase(status=ProcurementStatus.CANCELLED, expected=date(2026, 12, 10)),
        purchase(status=ProcurementStatus.QUARANTINE, expected=date(2026, 12, 10)),
    )
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) is None


def test_other_project_and_other_article_are_ignored(erp):
    factory, store = erp
    store(
        purchase(project="728К.3", expected=date(2026, 12, 10)),
        purchase(project="728К.21", expected=date(2026, 12, 10)),
        purchase(article="OTHER", expected=date(2026, 12, 10)),
        purchase(article=None, expected=date(2026, 12, 10)),
    )
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) is None


def test_only_marked_missing_positions_of_waiting_requests_get_an_arrival(erp):
    factory, store = erp
    store(purchase(expected=date(2026, 12, 15)))
    absent, covered = need(absent=True), replace(need(), reserved=Decimal("10"))
    short = replace(need(), reserved=Decimal("4"))
    waiting = request(absent, covered, short)
    issued = request(need(absent=True), status=FulfillmentStatus.ISSUED)

    result = arrivals_for_requests([waiting, issued], factory)

    assert result[absent.id] is not None
    assert short.id not in result and covered.id not in result
    assert all(line.id not in result for line in issued.lines)


def test_no_procurement_factory_gives_none_and_no_project_is_skipped():
    line = need(absent=True)
    assert arrivals_for_requests([request(line)], None) == {line.id: None}
    assert arrivals_for_requests([request(need(absent=True), purpose="Ручная заявка")], None) == {}


def test_nearest_future_date_beats_an_earlier_overdue_one(erp):
    factory, store = erp
    store(purchase(expected=date(2026, 10, 21), order="ЗК-OLD"), purchase(expected=date(2026, 12, 20), order="ЗК-NEW"),
          purchase(expected=date(2026, 12, 12), order="ЗК-NEAR"))
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 12, 12), "expected", "ЗК-NEAR")


def test_today_counts_as_not_in_the_past(erp):
    factory, store = erp
    store(purchase(expected=TODAY, order="ЗК-1"))
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(TODAY, "expected", "ЗК-1")


def test_only_overdue_dates_give_the_latest_one_marked_overdue(erp):
    factory, store = erp
    store(purchase(expected=date(2026, 10, 1), order="ЗК-A"), purchase(expected=date(2026, 10, 21), order="ЗК-B"),
          purchase(expected=None, planned=date(2026, 11, 30), order="ЗК-PLAN"))
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 10, 21), "expected", "ЗК-B", overdue=True)


def test_future_planned_date_beats_overdue_expected(erp):
    factory, store = erp
    store(purchase(expected=date(2026, 10, 21), order="ЗК-A"), purchase(expected=None, planned=date(2026, 12, 15), order="ЗК-P"))
    line = need(absent=True)

    assert arrival_of(factory, request(line), line) == KitArrival(date(2026, 12, 15), "planned", "ЗК-P")


def test_line_not_marked_missing_is_ignored_even_with_an_earlier_date(erp):
    factory, store = erp
    store(purchase(expected=date(2026, 12, 20), order="ЗК-1"), purchase(article="OTHER", expected=date(2026, 12, 9), order="ЗК-2"))
    marked, unmarked = need(absent=True), need("OTHER")
    req = request(marked, unmarked)

    result = arrivals_for_requests([req], factory, TODAY)

    assert result[marked.id] == KitArrival(date(2026, 12, 20), "expected", "ЗК-1")
    assert unmarked.id not in result


def test_default_today_is_the_moscow_date(erp, monkeypatch):
    factory, store = erp
    store(purchase(expected=date(2026, 12, 7), order="ЗК-1"))
    line = need(absent=True)
    monkeypatch.setattr("app.workflows.kit_arrival.shop_today", lambda: date(2026, 12, 8))

    assert arrivals_for_requests([request(line)], factory)[line.id].overdue is True
