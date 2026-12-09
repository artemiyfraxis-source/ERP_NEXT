"""A new run of a КБ reaches its kit request (owner 02.12.2026, 115К.5: «заявка на комплектацию там же тоже не бьётся»)."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.modules.fulfillment.domain import (
    FulfillmentLine,
    FulfillmentRequest,
    FulfillmentStatus,
    FulfillmentValidationError,
    ItemNeed,
    LotSnapshot,
)

NOW = datetime(2026, 12, 2, 10, 0)


def line(name: str, requirement: str, article: str = "") -> FulfillmentLine:
    return FulfillmentLine.create(article=article or name, name=name, unit="шт", requirement=Decimal(requirement))


def need(name: str, quantity: str, unit: str = "шт") -> ItemNeed:
    return ItemNeed(article=name, name=name, unit=unit, need=Decimal(quantity))


LOT = LotSnapshot(
    lot_id=UUID("40000000-0000-0000-0000-000000000001"), warehouse="ЦАР", grn="FRX.26.0000001", package="",
    storage_location="1F4",
)


def kit(*lines: FulfillmentLine) -> FulfillmentRequest:
    return FulfillmentRequest.create(
        number="REQ.26.0000142", source_idempotency_key="kitset:115К.5:КБ1", source_fingerprint="f",
        requester="Технолог", purpose="115К.5 · КБ1", deadline=date(2026, 12, 20), lines=tuple(lines), created_at=NOW,
    )


def totals(request: FulfillmentRequest) -> dict[str, Decimal]:
    found: dict[str, Decimal] = {}
    for item in request.lines:
        found[item.name] = found.get(item.name, Decimal("0")) + item.requirement
    return found


def test_growth_adds_a_waiting_line_under_the_position_and_reopens_a_complete_kit():
    """The manual prod fix of REQ.26.0000142: a bound position gets a waiting line with its `requirement_id`."""
    housing, wire = line("Корпус", "10"), replace(line("Провод", "15"), unit="м")
    request = kit(housing, wire).bind_line(housing.id, LOT, Decimal("10"), "шт")
    request = request.bind_line(wire.id, replace(LOT, grn="FRX.26.0000002"), Decimal("15"), "м")
    assert request.status is FulfillmentStatus.COMPLETE

    grown = request.resized((need("Корпус", "90"), need("Провод", "135", "м")))

    assert totals(grown) == {"Корпус": Decimal("90"), "Провод": Decimal("135")}
    added = [item for item in grown.lines if item.waiting]
    assert [(item.name, item.requirement, item.unit) for item in added] == [
        ("Корпус", Decimal("80"), "шт"), ("Провод", Decimal("120"), "м"),
    ]
    assert added[0].requirement_id == housing.requirement_id and added[0].id != housing.id
    assert (grown.status, grown.version) == (FulfillmentStatus.UNDERFILLED, request.version + 1)
    assert grown.shortfall == "Корпус (ГРН не выбран): −80; Провод (ГРН не выбран): −120"


def test_a_position_in_another_unit_than_the_kitset_is_left_alone_with_a_note():
    """Prod 115К.5, 03.12: the position is in pieces, the kitset says metres. Review of #1297: pieces and metres are never
    added together — the run change leaves the position as it is and НЕДОБОР says the person recounts it."""
    cable = line("Кабель витой, длина 3м", "10")
    request = kit(cable).bind_line(cable.id, LOT, Decimal("10"), "шт")

    grown = request.resized((need("Кабель витой, длина 3м", "90", "м"),))

    assert [(item.requirement, item.unit) for item in grown.lines] == [(Decimal("10"), "шт")]
    assert "Кабель витой, длина 3м: единица позиции (шт) отличается от спецификации (м) — пересчитайте количество сами" in grown.shortfall


def test_growth_adds_to_a_waiting_line_and_a_new_request_stays_new():
    housing = line("Корпус", "10")
    grown = kit(housing).resized((need("Корпус", "25"),))
    assert [(item.id, item.requirement) for item in grown.lines] == [(housing.id, Decimal("25"))]
    assert grown.status is FulfillmentStatus.NEW


def test_shrink_takes_waiting_lines_first_and_drops_emptied_ones():
    housing = line("Корпус", "90")
    request = kit(housing).bind_line(housing.id, LOT, Decimal("10"), "шт")  # 10 bound + 80 waiting
    shrunk = request.resized((need("Корпус", "30"),))
    assert [(item.lot is not None, item.requirement) for item in shrunk.lines] == [(True, Decimal("10")), (False, Decimal("20"))]

    down = request.resized((need("Корпус", "10"),))
    assert [(item.lot is not None, item.requirement) for item in down.lines] == [(True, Decimal("10"))]

    with pytest.raises(FulfillmentValidationError, match="ещё 5.*снимите ГРН"):
        request.resized((need("Корпус", "5"),))


def test_shrink_refuses_to_cut_an_off_book_line():
    housing = line("Корпус", "10")
    request = kit(housing).mark_off_book(housing.id)
    with pytest.raises(FulfillmentValidationError, match="есть, но не заведено"):
        request.resized((need("Корпус", "4"),))


def test_new_position_gets_a_line_and_a_gone_one_needs_zero():
    housing, tube = line("Корпус", "10"), line("Трубка", "3")
    resized = kit(housing, tube).resized((need("Корпус", "10"), need("Провод", "15", "м")))
    assert totals(resized) == {"Корпус": Decimal("10"), "Провод": Decimal("15")}
    wire = next(item for item in resized.lines if item.name == "Провод")
    assert (wire.unit, wire.requirement_id) == ("м", wire.id)


def test_same_needs_change_nothing():
    housing = line("Корпус", "10", article="43025-0400")
    request = kit(housing)
    assert request.resized((ItemNeed(article=" 43025-0400 ", name="корпус", unit="шт", need=Decimal("10")),)) is request


@pytest.mark.parametrize(("status", "message"), [
    (FulfillmentStatus.READY, "сначала верните комплект в комплектацию"),
    (FulfillmentStatus.ISSUED, "Довыдачей"),
    (FulfillmentStatus.RETURNED, "Довыдачей"),
    (FulfillmentStatus.DONE, "Довыдачей"),
    (FulfillmentStatus.CANCELLED, "не меняют"),
])
def test_a_kit_past_picking_is_not_resized(status, message):
    request = replace(kit(line("Корпус", "10")), status=status)
    with pytest.raises(FulfillmentValidationError, match=message):
        request.resized((need("Корпус", "20"),))


def test_a_kit_split_by_issue_picked_is_not_resized_while_its_dovydacha_holds_the_rest():
    """Review repro: «Выдать набранное» moved the waiting lines into a «Довыдача»; resizing the main kit alone would ask
    for that part twice (B 10 in the main + B 5 in the Довыдача for a need of 10)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import app.main  # noqa: F401 — every table of the schema is registered
    from app.modules.fulfillment.application import ResizeToRunCommand, resize_to_run
    from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
    from app.shared.persistence import create_schema
    from tests.factories import Actor

    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    a, b = line("A", "10"), line("B", "5")
    main = kit(a, b).bind_line(a.id, LOT, Decimal("10"), "шт")
    kept, moved = main.split_picked()
    extra = FulfillmentRequest.remainder_of(
        main, moved, number="REQ.26.0000143", source_idempotency_key="extra", source_fingerprint="f", created_at=NOW,
    )
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        uow.fulfillment.add(kept)
        uow.fulfillment.add(extra)
        uow.commit()
    actor = Actor(id=UUID("40000000-0000-0000-0000-000000000009"), name="Мастер", department="Производство")
    command = ResizeToRunCommand(
        request_id=kept.id, expected_version=kept.version, needs=(need("A", "20"), need("B", "10")),
        run_from="1", run_to="2", actor=actor, now=NOW,
    )

    with pytest.raises(FulfillmentValidationError, match="уже оформлена довыдача REQ.26.0000143 — недостающее под новый тираж"):
        resize_to_run(command, SqlAlchemyFulfillmentUnitOfWork(sessions))
    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:
        assert totals(uow.fulfillment.get(kept.id)) == {"A": Decimal("10")}

    with SqlAlchemyFulfillmentUnitOfWork(sessions) as uow:  # the Довыдача cancelled: its need is dropped, the main kit follows
        uow.fulfillment.add(replace(uow.fulfillment.get(extra.id), status=FulfillmentStatus.CANCELLED))
        uow.commit()
    resized = resize_to_run(command, SqlAlchemyFulfillmentUnitOfWork(sessions))
    assert totals(resized) == {"A": Decimal("20"), "B": Decimal("10")}
    engine.dispose()
