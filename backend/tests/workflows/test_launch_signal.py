"""«Задание можно запускать» идёт за выданным количеством, а не за способом выдачи (обход 27.12.2026): КБ, отданная в цех
порциями, заводит планированию ту же задачу, что и выданная целиком, — когда ушла последняя штука, и ровно одну."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.main import app
from app.modules.fulfillment.application import (
    BindLotCommand, CloseRemainderCommand, ConfirmOverReportCommand, CreateExtraIssueCommand, ExtraIssueLine,
    ReturnDisposition, ReturnToStockCommand, bind_lot, close_remainder, confirm_over_report, create_extra_issue,
    return_to_stock,
)
from app.modules.operations.infrastructure import SqlAlchemyOperationsUnitOfWork
from app.modules.production.application import LaunchProductionCommand, launch_production
from app.modules.production.domain import ProductionOperation
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.shared.clock import shop_now
from app.shared.events import AuditEvent
from app.shared.persistence import SqlAlchemyAuditRepository
from app.workflows.arbiter import close_followed_up, dispatch_next_trigger, feed_triggers
from tests.fulfillment.test_issue_one_window import (  # noqa: F401 — `shop` is a fixture
    ACTOR, HOUSING, NOW, PROJECT, TERMINAL, Shop, _item, _portioned, _window, shop,
)

TITLE = f"Задание можно запускать: {PROJECT}"


def _at(hours: int) -> datetime:
    return NOW + timedelta(hours=hours)


def _arbiter(shop: Shop) -> None:
    """Один проход воркера: события журнала → очередь → задачи."""
    feed_triggers(_at(100), shop.sessions)
    while dispatch_next_trigger(_at(100), shop.sessions) is not None:
        pass


def _signals(shop: Shop) -> list[tuple]:
    _arbiter(shop)
    with SqlAlchemyOperationsUnitOfWork(shop.sessions) as uow:
        return [(task.title, task.module, task.subject_id, task.status.value, task.created_at)
                for task in uow.project_tasks.list() if task.kind == "launch_task"]


def _hand_out(shop: Shop, hours: int, *items: tuple) -> None:
    app.dependency_overrides[shop_now] = lambda: _at(hours)
    _window(shop, *items)


def _return_one_housing(shop: Shop, kit, hours: int) -> None:
    current = shop.request(kit)
    line = next(line for line in current.lines if line.name == HOUSING and line.issued > 0)
    return_to_stock(ReturnToStockCommand(kit.id, current.version, ACTOR, _at(hours), (
        ReturnDisposition(line.id, Decimal("1"), Decimal("0"), Decimal("0")),
    )), shop.uow())


def _launch(shop: Shop, kit=None, hours: int = 2) -> None:
    launch_production(LaunchProductionCommand(
        idempotency_key=str(uuid4()), project=PROJECT, item="КБ1", name="Жгут", quantity=20,
        fulfillment_request_id=kit.id if kit is not None else None, deadline=None, actor=ACTOR, now=_at(hours),
        operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Подготовить кабель",
            seconds_per_unit=Decimal("60"), setup_seconds=Decimal("0"), quantity=20,
        ),),
    ), SqlAlchemyProductionUnitOfWork(shop.sessions))


def _extra(shop: Shop, kit):
    """Довыдача 3 клемм к КБ, набранная."""
    extra = create_extra_issue(CreateExtraIssueCommand(
        request_id=kit.id, idempotency_key="extra", reason="брак при опрессовке", actor=ACTOR, now=NOW,
        lines=(ExtraIssueLine(f"КД-{TERMINAL}", TERMINAL, "шт", Decimal("3")),),
    ), shop.uow())
    lot = shop.lots()["FRX.26.0000016"]
    return bind_lot(BindLotCommand(extra.id, extra.version, ACTOR, NOW, extra.lines[0].id, lot.id), shop.uow())


# ── Одно правило для «целиком» и «порциями» ──────────────────────────────────────────────────────────────────────────

# Способ выдачи КБ на 20 шт: порции по порядку, None — целиком; «возврат» — вернули на склад один корпус.
WAYS = {
    "целиком": (None,),
    "одной порцией на все 20": (20,),
    "две порции": (5, 15),
    "три порции с возвратом между ними": (5, 5, "возврат", 10),
    "по одной и остаток": (1, 1, 18),
}


@pytest.mark.parametrize("steps", WAYS.values(), ids=WAYS)
def test_the_signal_comes_with_the_last_piece_however_the_kit_was_issued(shop, steps):  # noqa: F811
    kit = _portioned(shop)
    for hours, step in enumerate(steps, 1):
        assert _signals(shop) == []  # пока выдано не всё, запускать весь тираж не с чем
        if step == "возврат":
            _return_one_housing(shop, kit, hours)
        else:
            _hand_out(shop, hours, (kit, "whole") if step is None else (kit, "portion", step))

    signal = (f"{TITLE} КБ1", "production", kit.id, "open", _at(len(steps)))
    assert _signals(shop) == [signal]
    assert _signals(shop) == [signal]  # следующий проход второй задачи не ставит


@pytest.mark.parametrize("steps", [(None,), (5, 15)], ids=["целиком", "порциями"])
def test_more_than_the_run_adds_no_second_signal(shop, steps):  # noqa: F811
    """Сверх тиража: порцию больше остатка сервер не выдаёт, а довыдача к выданной КБ — та же открытая задача."""
    kit = _portioned(shop)
    for hours, step in enumerate(steps, 1):
        if step is not None:
            refused = shop.send("hand-out", {"requests": [_item(shop, kit, "portion", 21)]})
            assert refused.status_code == 422, refused.text
            assert _signals(shop) == []
        _hand_out(shop, hours, (kit, "whole") if step is None else (kit, "portion", step))
    _hand_out(shop, 6, (_extra(shop, kit), "whole"))

    assert _signals(shop) == [(f"{TITLE} КБ1", "production", kit.id, "open", _at(len(steps)))]


def test_a_confirmed_over_report_shrinks_the_kit_the_signal_waits_for(shop):  # noqa: F811
    """Выдано 5, сдано 10, перевыпуск подтверждён: в КБ осталось 15 — сигнал даёт порция, с которой ушли все 15."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    confirm_over_report(ConfirmOverReportCommand(kit.id, shop.request(kit).version, ACTOR, _at(2), 5, 10), shop.uow())
    assert _signals(shop) == []

    _hand_out(shop, 3, (kit, "portion", 10))

    assert _signals(shop) == [(f"{TITLE} КБ1", "production", kit.id, "open", _at(3))]


def test_each_kit_of_the_project_has_its_own_signal(shop):  # noqa: F811
    """Три КБ одним нажатием: КБ1 — вторая порция из двух, КБ2 — первая, КБ3 — целиком. Ждёт только КБ2."""
    first, second = _portioned(shop), _portioned(shop, "КБ2")
    third = shop.kit(f"{PROJECT} · КБ3 · Жгут", {TERMINAL: "100"}, kb_quantity=4)
    _hand_out(shop, 1, (first, "portion", 5))
    assert _signals(shop) == []

    _hand_out(shop, 2, (first, "portion", 15), (second, "portion", 5), (third, "whole"))
    assert sorted(_signals(shop)) == [
        (f"{TITLE} КБ1", "production", first.id, "open", _at(2)), (f"{TITLE} КБ3", "production", third.id, "open", _at(2)),
    ]

    _hand_out(shop, 3, (second, "portion", 15))
    assert (f"{TITLE} КБ2", "production", second.id, "open", _at(3)) in _signals(shop)


def test_an_extra_issued_between_portions_raises_the_signal_early_and_only_once(shop):  # noqa: F811
    """Так и на `main`: довыдача пишет «КБ выдана», и сигнал приходит раньше последней штуки. Последняя порция застаёт
    открытую задачу и ничего не добавляет."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    extra = _extra(shop, kit)
    _hand_out(shop, 3, (extra, "whole"))
    early = [(f"{TITLE} КБ1", "production", extra.id, "open", _at(3))]
    assert _signals(shop) == early

    _hand_out(shop, 4, (kit, "portion", 15))

    assert _signals(shop) == early


# ── Когда сигнала нет или он гаснет ──────────────────────────────────────────────────────────────────────────────────


def test_portions_handled_late_give_one_signal_dated_by_the_last(shop):  # noqa: F811
    """Воркер стоял: обе порции разбираются разом, а заявка уже «Готово». Первая порция сигнал не заводит."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _hand_out(shop, 2, (kit, "portion", 15))

    assert _signals(shop) == [(f"{TITLE} КБ1", "production", kit.id, "open", _at(2))]


def test_portions_older_than_the_rule_are_not_replayed(shop):  # noqa: F811
    """КБ1 выдана порциями до 27.12.2026 — в очередь не идёт ничего; КБ2 начата до, а последняя порция ушла в 00:00 27.12."""
    before, across = _portioned(shop), _portioned(shop, "КБ2")
    midnight = -NOW.hour
    _hand_out(shop, midnight - 5, (before, "portion", 5))
    _hand_out(shop, midnight - 1, (before, "portion", 15), (across, "portion", 5))
    assert feed_triggers(_at(100), shop.sessions) == 0
    assert _signals(shop) == []

    _hand_out(shop, midnight, (across, "portion", 15))

    assert feed_triggers(_at(100), shop.sessions) == 1
    assert _signals(shop) == [(f"{TITLE} КБ2", "production", across.id, "open", _at(midnight))]
    assert feed_triggers(_at(100), shop.sessions) == 0


@pytest.mark.parametrize("linked", [True, False], ids=["по комплекту", "без комплекта"])
def test_no_signal_when_the_job_already_runs_since_the_first_portion(shop, linked):  # noqa: F811
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _launch(shop, kit if linked else None, hours=2)
    _hand_out(shop, 3, (kit, "portion", 15))

    assert _signals(shop) == []


def test_a_launch_closes_the_signal_of_a_kit_issued_in_portions(shop):  # noqa: F811
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _hand_out(shop, 2, (kit, "portion", 15))
    assert [signal[3] for signal in _signals(shop)] == ["open"]

    _launch(shop, kit, hours=4)

    assert close_followed_up(_at(5), shop.sessions) == 1
    assert [signal[3] for signal in _signals(shop)] == ["done"]


def test_a_closed_remainder_is_not_a_hand_out(shop):  # noqa: F811
    """«Закрыть остаток»: изготовление остановлено, тираж не выдан — запускать не зовём."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    close_remainder(CloseRemainderCommand(kit.id, shop.request(kit).version, ACTOR, _at(2), "заказ сократили"), shop.uow())

    assert shop.request(kit).status.value == "Готово"
    assert _signals(shop) == []


@pytest.mark.parametrize("details", [
    {}, {"after": 20}, {"after": None, "kb_quantity": 20}, {"after": "x", "kb_quantity": 20}, {"after": 5, "kb_quantity": None},
], ids=str)
def test_a_portion_event_that_does_not_say_how_much_gives_no_signal_and_no_error(shop, details):  # noqa: F811
    kit = _portioned(shop)
    with shop.sessions() as session:
        SqlAlchemyAuditRepository(session).add(AuditEvent(
            id=uuid4(), aggregate_id=kit.id, event_type="fulfillment.issued_portion", actor=ACTOR, occurred_at=_at(1),
            details=details,
        ))
        session.commit()

    assert _signals(shop) == []
