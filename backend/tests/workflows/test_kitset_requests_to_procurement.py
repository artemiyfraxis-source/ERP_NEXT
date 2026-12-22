"""Requests filed from the techcard/spec go to Procurement at once (owner, 06.10).

«Заказать недостающее» and the calc requests made with a new project are handed off in the same transaction as
they are created: «В работе» in «Заявки», one `procurement.requested` without a buyer, and the consumer makes a
«Новый» line in «Неразобранные». Nobody presses «В закупку»; the one who filed them is not the buyer.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.procurement.application import dispatch_next_procurement_requested
from app.modules.procurement.domain import ProcurementStatus
from app.modules.requests.application import (
    CalcSpreadsheet,
    CreateRequestsCommand,
    WithdrawRequestCommand,
    create_requests,
    withdraw_request,
)
from app.modules.requests.domain import RequestDraft, RequestStatus
from app.modules.requests.infrastructure import SqlAlchemyRequestRepository
from app.shared.http_auth import authenticated_principal
from app.shared.persistence import OutboxMessageRow
from app.workflows.project_kitset import KitsetRequestsCommand, create_kitset_requests
from tests.factories import Actor
from tests.procurement.test_backorder_flow import db  # noqa: F401 — fixture
from tests.techcards.test_kitset_api import _load, _principal, kitset_api  # noqa: F401 — fixture

NOW = datetime(2026, 9, 29, 10, 0)
LATER = datetime(2026, 9, 29, 10, 5)
ENGINEER = Actor(name="Технолог", department="Производство")
POINT = "г. Москва, ул. 6-я Радиальная, д. 17"
ZPK = [
    ["№", "Тип", "Обозначение", "На проект", "Цена  без НДС", "Цена с НДС", "Ссылка", "Место поставки"],
    ["1", "Кабель", "МГТФ 0,35", "12,5", "1 000,50", "1 200,60", "https://x.test/a", "Россия"],
    ["2", "Разъём", "DB-9M", "4", "", "", "", "Китай"],
    ["3", "Разъём", "Без количества", "", "", "", "", ""],
]


class FakeCalc:
    def read_calc(self, spreadsheet_id):
        return CalcSpreadsheet(title="708К.4 Расчёт", zpk_grid=ZPK, project_cell="708К.4")


def kitset_requests(db, reader=FakeCalc):  # noqa: F811
    return create_kitset_requests(
        KitsetRequestsCommand(
            project="708К.4", url="https://docs.google.com/spreadsheets/d/1calc/edit", purpose="Обеспечение производства",
            delivery_point=POINT, procurement_deadline=date(2026, 10, 20), actor=ENGINEER, now=NOW,
        ),
        db.requests,
        reader,
    )


def outbox(sessions):
    with sessions() as session:
        return session.scalars(
            select(OutboxMessageRow).where(OutboxMessageRow.topic == "procurement.requested")
        ).all()


def drain(procurement_uow):
    lines = []
    while (line := dispatch_next_procurement_requested(LATER, procurement_uow())) is not None:
        lines.append(line)
    return lines


def test_calc_requests_of_a_new_project_land_unassigned_in_procurement(db):  # noqa: F811
    result = kitset_requests(db)

    assert (result.created, result.skipped) == (2, ("Без количества",))
    with db.requests() as uow:
        filed = list(uow.requests.recent(100))
    assert {(row.name, row.status, row.procurement_actor) for row in filed} == {
        ("МГТФ 0,35", RequestStatus.IN_WORK, None), ("DB-9M", RequestStatus.IN_WORK, None),
    }
    messages = outbox(db.sessions)
    assert {message.idempotency_key for message in messages} == {
        f"request:{row.id}:procurement:v2" for row in filed
    }
    assert {message.payload["buyer_id"] for message in messages} == {None}

    lines = drain(db.procurement)

    assert sorted((line.calculated_name, line.status, line.buyer) for line in lines) == [
        ("DB-9M", ProcurementStatus.NEW, None), ("МГТФ 0,35", ProcurementStatus.NEW, None),
    ]
    assert {line.source_request_id for line in lines} == {row.id for row in filed}

    again = kitset_requests(db)

    assert (again.created, again.existing) == (0, 2)
    assert len(outbox(db.sessions)) == 2
    assert drain(db.procurement) == []


@pytest.mark.parametrize("mounting", [False, True])
def test_calc_printer_tape_is_warning_only_and_mounting_tape_is_ordered(db, monkeypatch, mounting):  # noqa: F811
    rows = [ZPK[0], ["1", "Др", "Лента Vell VL-S641", "0,9", "", "", "", ""]]
    if mounting:
        rows.append(["2", "Др", "Лента монтажная 3M", "0,9", "", "", "", ""])
    monkeypatch.setitem(globals(), "ZPK", rows)
    result = kitset_requests(db)
    assert result.created == int(mounting)
    assert len(result.skipped) == 1 and "расходник маркиратора" in result.skipped[0]
    with db.requests() as uow:
        requests = uow.requests.recent(100)
    assert [row.name for row in requests] == (["Лента монтажная 3M"] if mounting else [])
    assert [line.calculated_name for line in drain(db.procurement)] == (["Лента монтажная 3M"] if mounting else [])


def test_printed_marks_of_the_calc_are_not_bought_and_a_bought_tag_is(db, monkeypatch):  # noqa: F811
    monkeypatch.setitem(globals(), "ZPK", [
        ZPK[0], ["1", "ТУТ", "Маркировка 2/1мм", "6928", "", "", "", ""],
        ["2", "Др", 'Маркировка "CAN2 + Зав.номер" 6/3мм', "12", "", "", "", ""],
        ["3", "Др", "TMS-SCE-1K-1/4-2.0-4", "10", "", "", "", ""],
    ])

    result = kitset_requests(db)

    assert result.created == 1
    assert len(result.skipped) == 2 and all("расходник маркиратора" in text for text in result.skipped)
    assert [line.calculated_name for line in drain(db.procurement)] == ["TMS-SCE-1K-1/4-2.0-4"]


def test_order_missing_lands_unassigned_in_procurement_and_never_twice(kitset_api):  # noqa: F811
    client, _lot = kitset_api
    app.dependency_overrides[authenticated_principal] = _principal({"projects": "edit", "newrequest": "edit"})
    assert _load(client, deadline="2026-10-20").status_code == 200

    ordered = client.post("/api/techcards/kitsets/708К.4/order-missing", json={})

    assert ordered.status_code == 200, ordered.text
    assert len(ordered.json()["created"]) == 3
    with app.state.uow_factory() as uow:
        filed = [row for row in uow.requests.recent(100) if row.creation_key.startswith("kitset-missing:")]
        keys = {row.id: uow.outbox.by_idempotency_key(f"request:{row.id}:procurement:v2") for row in filed}
    assert {(row.status, row.procurement_actor) for row in filed} == {(RequestStatus.IN_WORK, None)}
    assert all(message is not None for message in keys.values())
    assert {message.payload["buyer_id"] for message in keys.values()} == {None}

    repeat = client.post("/api/techcards/kitsets/708К.4/order-missing", json={}).json()
    assert repeat["created"] == []

    lines = drain(app.state.procurement_uow_factory)

    assert {(line.source_request_id, line.status, line.buyer) for line in lines} == {
        (row.id, ProcurementStatus.NEW, None) for row in filed
    }
    after = client.post("/api/techcards/kitsets/708К.4/order-missing", json={}).json()
    assert after["created"] == []
    assert drain(app.state.procurement_uow_factory) == []


def file_new(db, creation_key, *names):  # noqa: F811
    """Requests of 708К.4 that are still «Новый» — the only ones their author can withdraw."""
    drafts = tuple(
        RequestDraft(
            purpose="Обеспечение производства", delivery_point=POINT, name=name, item_type="Кабель",
            quantity=Decimal("1"), unit="м", quality_document="Нет", procurement_deadline=date(2026, 10, 20),
            planned_date=date(2026, 10, 20), project_reference="708К.4",
        )
        for name in names
    )
    return create_requests(CreateRequestsCommand(creation_key, drafts, ENGINEER, NOW), db.requests())


def withdraw(db, *requests):  # noqa: F811
    for request in requests:
        withdraw_request(
            WithdrawRequestCommand(request.id, request.version, ENGINEER, LATER, reason="ошиблись"), db.requests(),
        )


def statuses(db):  # noqa: F811
    with db.requests() as uow:
        return sorted(request.status.value for request in uow.requests.recent(100))


def test_withdrawn_requests_do_not_count_as_the_project_having_requests(db):  # noqa: F811
    withdraw(db, *file_new(db, "manual", "Трубка", "Стяжка"))

    result = kitset_requests(db)

    assert (result.created, result.existing) == (2, 0)
    assert statuses(db) == ["В работе", "В работе", "Отменено", "Отменено"]


def test_only_the_live_requests_of_the_project_are_counted(db):  # noqa: F811
    gone, _kept = file_new(db, "manual", "Трубка", "Стяжка")
    withdraw(db, gone)

    result = kitset_requests(db)

    assert (result.created, result.existing) == (0, 1)
    assert statuses(db) == ["Новый", "Отменено"]


@pytest.mark.parametrize("names", [("МГТФ 0,35", "DB-9M"), ("Трубка",)])
def test_a_withdrawn_calc_batch_is_filed_anew_not_handed_back(db, names):  # noqa: F811
    """A batch from before 06.10 waits «Новый» under the calc creation key and can be withdrawn."""
    withdraw(db, *file_new(db, "kitset-requests:708К.4", *names))

    result = kitset_requests(db)

    assert (result.created, result.existing) == (2, 0)
    assert statuses(db).count("В работе") == 2
    assert len(outbox(db.sessions)) == 2
    again = kitset_requests(db)
    assert (again.created, again.existing) == (0, 2)
    assert len(outbox(db.sessions)) == 2


def test_a_double_click_after_a_withdrawn_batch_files_one_batch(db):  # noqa: F811
    """The second click lands while the first still reads the calculation: both count nothing, the key holds them."""
    withdraw(db, *file_new(db, "kitset-requests:708К.4", "Трубка"))
    second = []

    class ClickedTwice(FakeCalc):
        def read_calc(self, spreadsheet_id):
            if not second:
                second.append(None)
                second[0] = kitset_requests(db)
            return super().read_calc(spreadsheet_id)

    first = kitset_requests(db, ClickedTwice)

    assert (second[0].created, first.created) == (2, 2)
    assert statuses(db).count("В работе") == 2
    assert len(outbox(db.sessions)) == 2


def test_an_old_withdrawn_batch_is_seen_outside_the_newest_requests(db, monkeypatch):  # noqa: F811
    """The key comes from the project's own requests: a batch pushed out of the newest-first feed still counts."""
    withdraw(db, *file_new(db, "kitset-requests:708К.4", "Трубка"))
    with monkeypatch.context() as patch:
        patch.setattr(SqlAlchemyRequestRepository, "recent", lambda self, limit, search="": [])
        result = kitset_requests(db)

    assert (result.created, result.existing) == (2, 0)
    assert statuses(db) == ["В работе", "В работе", "Отменено"]
