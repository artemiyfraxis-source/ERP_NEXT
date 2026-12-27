"""«Задание можно запускать» идёт за выданным количеством, а не за способом выдачи (обход 27.12.2026): КБ, отданная в цех
порциями, заводит планированию ту же задачу, что и выданная целиком, — когда ушла последняя штука, и ровно одну."""

from datetime import datetime, timedelta
from decimal import Decimal
from itertools import product
from uuid import uuid4

import pytest

from app.main import app
from app.modules.fulfillment.application import (
    BindLotCommand, CloseRemainderCommand, ConfirmOverReportCommand, CreateExtraIssueCommand, ExtraIssueLine,
    ReturnDisposition, ReturnToStockCommand, bind_lot, close_remainder, confirm_over_report, create_extra_issue,
    return_to_stock,
)
from app.modules.operations.application import CloseProjectTaskCommand, close_project_task
from app.modules.operations.infrastructure import ProjectTaskRow, SqlAlchemyOperationsUnitOfWork
from app.modules.production.application import KbRunExceeded, LaunchProductionCommand, check_kb_run, launch_production
from app.modules.production.domain import ProductionOperation
from app.modules.production.infrastructure import ProductionTaskRow, SqlAlchemyProductionUnitOfWork
from app.shared.clock import shop_now
from app.shared.events import AuditEvent
from app.shared.persistence import SqlAlchemyAuditRepository
from app.workflows.arbiter import apply_pass, close_followed_up, dispatch_next_trigger, feed_triggers, plan_pass
from tests.fulfillment.test_issue_one_window import (  # noqa: F401 — `shop` is a fixture
    ACTOR, HOUSING, NOW, PROJECT, TERMINAL, Shop, _item, _portioned, _window, shop,
)
from tests.workflows.test_arbiter import set_run, write_off

TITLE = f"Задание можно запускать: {PROJECT}"


def _title(kb: str, rest: int = 20) -> str:
    return f"{TITLE} {kb} выдана полностью — осталось запустить {rest} шт"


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


def _launch(shop: Shop, kit=None, hours: int = 2, quantity: int = 20, state: str = "Запущено", short: int = 0):
    job = launch_production(LaunchProductionCommand(
        idempotency_key=str(uuid4()), project=PROJECT, item="КБ1", name="Жгут", quantity=quantity,
        fulfillment_request_id=kit.id if kit is not None else None, deadline=None, actor=ACTOR, now=_at(hours),
        operations=(ProductionOperation.create(
            position=1, code="OP-01", stage="Разделка", description="Подготовить кабель",
            seconds_per_unit=Decimal("60"), setup_seconds=Decimal("0"), quantity=quantity,
        ),),
    ), SqlAlchemyProductionUnitOfWork(shop.sessions))
    if state != "Запущено":
        _set_job(shop, job.id, state, _at(hours), short)
    return job.id


def _set_job(shop: Shop, job_id, state: str, when: datetime, short: int = 0) -> None:
    with shop.sessions() as session:
        row = session.get(ProductionTaskRow, job_id)
        row.status, row.finished_short = state, short
        if state == "Выполнено":
            row.finished_at, row.finished_by, row.finish_basis = when, "Мастер", "stages"
        session.commit()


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

    signal = (_title("КБ1"), "production", kit.id, "open", _at(len(steps)))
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

    assert _signals(shop) == [(_title("КБ1"), "production", kit.id, "open", _at(len(steps)))]


def test_a_confirmed_over_report_shrinks_the_kit_the_signal_waits_for(shop):  # noqa: F811
    """Выдано 5, сдано 10, перевыпуск подтверждён: в КБ осталось 15 — сигнал даёт порция, с которой ушли все 15."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    confirm_over_report(ConfirmOverReportCommand(kit.id, shop.request(kit).version, ACTOR, _at(2), 5, 10), shop.uow())
    assert _signals(shop) == []

    _hand_out(shop, 3, (kit, "portion", 10))

    assert _signals(shop) == [(_title("КБ1"), "production", kit.id, "open", _at(3))]


def test_each_kit_of_the_project_has_its_own_signal(shop):  # noqa: F811
    """Три КБ одним нажатием: КБ1 — вторая порция из двух, КБ2 — первая, КБ3 — целиком. Ждёт только КБ2."""
    first, second = _portioned(shop), _portioned(shop, "КБ2")
    third = shop.kit(f"{PROJECT} · КБ3 · Жгут", {TERMINAL: "100"}, kb_quantity=4)
    _hand_out(shop, 1, (first, "portion", 5))
    assert _signals(shop) == []

    _hand_out(shop, 2, (first, "portion", 15), (second, "portion", 5), (third, "whole"))
    assert sorted(_signals(shop)) == [
        (_title("КБ1"), "production", first.id, "open", _at(2)), (_title("КБ3", 4), "production", third.id, "open", _at(2)),
    ]

    _hand_out(shop, 3, (second, "portion", 15))
    assert (_title("КБ2"), "production", second.id, "open", _at(3)) in _signals(shop)


def test_an_extra_issued_between_portions_raises_the_signal_early_and_only_once(shop):  # noqa: F811
    """Так и на `main`: довыдача пишет «КБ выдана», и сигнал приходит раньше последней штуки — без слов об остатке.
    Последняя порция застаёт открытую задачу и ничего не добавляет."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    extra = _extra(shop, kit)
    _hand_out(shop, 3, (extra, "whole"))
    early = [(f"{TITLE} КБ1", "production", extra.id, "open", _at(3))]
    assert _signals(shop) == early

    _hand_out(shop, 4, (kit, "portion", 15))

    assert _signals(shop) == early
    assert close_followed_up(_at(5), shop.sessions) == 0


# ── Сколько уже запущено ─────────────────────────────────────────────────────────────────────────────────────────────

ISSUED = {"целиком": (None,), "порциями": (5, 15)}
MOMENTS = ("до выдачи всего", "после")
CASES = [
    *((way, 0, "не запускали", False, moment) for way, moment in product(ISSUED, MOMENTS)),
    *product(ISSUED, (5, 20, 25), ("Запущено", "Выполнено", "Отменено"), (True, False), MOMENTS),
]


@pytest.mark.parametrize("way, quantity, state, linked, moment", CASES, ids=lambda value: str(value))
def test_only_the_launched_run_silences_the_signal(shop, way, quantity, state, linked, moment):  # noqa: F811
    """Один итог, как бы КБ ни выдали и когда бы ни запустили: запущено не меньше 20 — открытой задачи нет, меньше — есть и
    называет остаток. Отменённое задание не считается, выполненное считается, комплект в задании ни при чём."""
    kit = _portioned(shop)
    steps = ISSUED[way]
    early = moment != "после"
    for hours, step in enumerate(steps, 2):
        if early and quantity and hours == len(steps) + 1:
            _launch(shop, kit if linked else None, hours=1, quantity=quantity, state=state)
        _hand_out(shop, hours, (kit, "whole") if step is None else (kit, "portion", step))
    _arbiter(shop)
    if not early:
        assert [signal[0] for signal in _signals(shop)] == [_title("КБ1")]
        if quantity:
            _launch(shop, kit if linked else None, hours=6, quantity=quantity, state=state)
    close_followed_up(_at(7), shop.sessions)

    launched = 0 if state == "Отменено" else quantity
    still = [signal for signal in _signals(shop) if signal[3] == "open"]
    assert [signal[0] for signal in still] == ([] if launched >= 20 else [_title("КБ1", 20 - launched)])
    assert len(_signals(shop)) == (0 if early and launched >= 20 else 1)
    assert close_followed_up(_at(8), shop.sessions) == 0


@pytest.mark.parametrize("run_now", [25, 20, 10], ids=lambda run: f"тираж {run}")
@pytest.mark.parametrize("launched, lost", [(0, 0), (5, 0), (10, 0), (20, 0), (5, 1), (10, 1), (20, 1), (20, 11)])
@pytest.mark.parametrize("extra", [False, True], ids=["без довыдачи", "с довыдачей"])
def test_the_signal_names_exactly_what_the_launch_will_let_through(shop, run_now, launched, lost, extra):  # noqa: F811
    """Выдано 20, потом тираж сменили — заявка помнит 20, а доска и предел запуска считают по новому. Сигнал зовёт запустить
    ровно то, что запуск пропустит: 20 → 25 с довыдачей после запуска двадцати — 5 шт, 20 → 10 — не больше 10. `lost` —
    списано ОТК из запущенного: эти штуки снова в остатке."""
    set_run(shop.sessions, 20, PROJECT, _at(0))
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _hand_out(shop, 2, (kit, "portion", 15))
    _arbiter(shop)
    job = _launch(shop, None, hours=3, quantity=launched) if launched else None
    close_followed_up(_at(4), shop.sessions)
    if lost:
        write_off(shop.sessions, job, launched - lost, lost, now=_at(4))
    set_run(shop.sessions, run_now, PROJECT, _at(5))
    if extra:
        _hand_out(shop, 6, (_extra(shop, kit), "whole"))
    _arbiter(shop)
    close_followed_up(_at(7), shop.sessions)

    left = max(run_now - launched + lost, 0)
    with SqlAlchemyProductionUnitOfWork(shop.sessions) as uow:
        with pytest.raises(KbRunExceeded):
            check_kb_run(PROJECT, "КБ1", left + 1, run_now, uow)
        if left:
            check_kb_run(PROJECT, "КБ1", left, run_now, uow)
    # Запущены были все 20, а тираж подняли или часть списали: задача закрыта, новую приносит только довыдача.
    silent = not left or launched == 20 and not extra
    opened = [signal[0] for signal in _signals(shop) if signal[3] == "open"]
    whole = "" if run_now > 20 else " выдана полностью"
    assert opened == ([] if silent else [f"{TITLE} КБ1{whole} — осталось запустить {left} шт"])


def test_several_jobs_add_up_and_a_confirmed_shortage_does_not_count(shop):  # noqa: F811
    """5 по комплекту и 10 без него, из них 2 закрыты с нехваткой: запущено 13 — как «остаток к запуску» на доске."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _launch(shop, kit, hours=2, quantity=5)
    _launch(shop, None, hours=3, quantity=10, state="Выполнено", short=2)
    _hand_out(shop, 4, (kit, "portion", 15))
    assert [signal[0] for signal in _signals(shop)] == [_title("КБ1", 7)]

    _launch(shop, None, hours=5, quantity=7)

    assert close_followed_up(_at(6), shop.sessions) == 1
    assert [signal[3] for signal in _signals(shop)] == ["done"]


def test_the_rest_in_the_text_follows_the_launches(shop):  # noqa: F811
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "whole"))
    _arbiter(shop)
    _launch(shop, None, hours=2, quantity=5)
    assert close_followed_up(_at(3), shop.sessions) == 1
    assert [signal[0] for signal in _signals(shop)] == [_title("КБ1", 15)]
    assert close_followed_up(_at(4), shop.sessions) == 0  # второй проход ничего не пишет

    with shop.sessions() as session:
        job_id = session.query(ProductionTaskRow.id).scalar()
    _set_job(shop, job_id, "Отменено", _at(5))

    assert close_followed_up(_at(6), shop.sessions) == 1
    assert [signal[0] for signal in _signals(shop)] == [_title("КБ1")]


def test_a_task_raised_before_the_rest_was_named_keeps_its_text(shop):  # noqa: F811
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "whole"))
    _arbiter(shop)
    with shop.sessions() as session:
        session.query(ProjectTaskRow).one().title = f"{TITLE} КБ1"
        session.commit()
    _launch(shop, None, hours=2, quantity=5)

    assert close_followed_up(_at(3), shop.sessions) == 0
    assert [signal[0] for signal in _signals(shop)] == [f"{TITLE} КБ1"]


def test_a_task_closed_by_a_person_during_the_pass_is_not_rewritten(shop):  # noqa: F811
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "whole"))
    _arbiter(shop)
    _launch(shop, None, hours=2, quantity=5)
    with shop.sessions() as session:
        plan = plan_pass(session)
    ((task, title),) = plan.retitle
    assert title == _title("КБ1", 15)
    close_project_task(CloseProjectTaskCommand(task.id, ACTOR, _at(3)), SqlAlchemyOperationsUnitOfWork(shop.sessions))

    with shop.sessions() as session:
        apply_pass(session, plan, _at(3))
        session.commit()

    assert [(signal[0], signal[3]) for signal in _signals(shop)] == [(_title("КБ1"), "done")]


# ── Когда сигнала нет или он гаснет ──────────────────────────────────────────────────────────────────────────────────


def test_portions_handled_late_give_one_signal_dated_by_the_last(shop):  # noqa: F811
    """Воркер стоял: обе порции разбираются разом, а заявка уже «Готово». Первая порция сигнал не заводит."""
    kit = _portioned(shop)
    _hand_out(shop, 1, (kit, "portion", 5))
    _hand_out(shop, 2, (kit, "portion", 15))

    assert _signals(shop) == [(_title("КБ1"), "production", kit.id, "open", _at(2))]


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
    assert _signals(shop) == [(_title("КБ2"), "production", across.id, "open", _at(midnight))]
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
