"""«Продолжаю эту работу» (редизайн «Мои задания» 10.12, ревью RD1): сдача части начинает новую работу с остатком тех же
входных коробок — у сборки из нескольких входов, по своей доле и при работе за сотрудника; «в смену» — по календарю цеха."""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.production.application import Absence, AssignShareCommand, assign_share
from app.modules.production.domain import ProductionValidationError, WorkShift
from app.modules.production.cutting_infrastructure import SqlAlchemyCuttingRepository
from app.modules.production.execution import SubmitWorkCommand, submit_and_continue
from app.modules.production.workload import in_shift
from app.shared.clock import SHOP_TZ
from app.modules.production.traceability import WorkStatus
from tests.factories import Actor
from tests.production.test_network_execution import MASTER, NOW, OPERATOR, OPERATOR_ID, _made, _start, network_shop


def _hand_in(shop, work, good: str, *, actor=OPERATOR, performer=None, key=None):
    return submit_and_continue(SubmitWorkCommand(
        session_id=work.id, actor=actor, performer=performer, now=NOW + timedelta(minutes=5), idempotency_key=key,
        good_quantity=Decimal(good), defect_quantity=Decimal(0), continue_work=True,
    ), shop.factory())


def test_assembly_continues_with_every_input_box_and_stops_when_one_input_runs_out():
    shop = network_shop()
    cut_a = _made(shop, 1, "6")  # 2 на сборку
    cut_b = _made(shop, 2, "5")
    work = _start(shop, 3, cut_a, cut_b)

    *_rest, continued = _hand_in(shop, work, "1")
    assert continued is not None and continued.status is WorkStatus.ACTIVE
    with shop.factory() as uow:
        assert {item.box_id: item.quantity for item in uow.work.inputs(continued.id)} == {cut_a.id: Decimal(4), cut_b.id: Decimal(4)}

    # Нарезка А кончилась (4 шт = 2 сборки): сборку без одного из входов не начинают — продолжать нечего.
    *_rest, last = _hand_in(shop, continued, "2")
    assert last is None
    with shop.factory() as uow:
        assert uow.work.current(OPERATOR_ID) is None
    shop.engine.dispose()


def test_work_for_another_employee_continues_as_that_employee():
    shop = network_shop()
    work = _start(shop, 1)
    master = Actor(name="Мастер", department="Производство")
    *_rest, continued = _hand_in(shop, work, "3", actor=master, performer=OPERATOR)
    assert continued is not None and continued.operator_id == OPERATOR_ID
    with shop.factory() as uow:
        assert uow.work.current(OPERATOR_ID).id == continued.id
    shop.engine.dispose()


def test_own_share_handed_in_ends_the_work_even_if_the_stage_has_more():
    shop = network_shop()
    operation = shop.operation(2)  # нарезка Б: 1 шт на сборку, этап — 5 шт
    task, *_ = assign_share(AssignShareCommand(
        task_id=shop.task.id, expected_version=shop.task.version, operation_id=operation.id, operator_id=OPERATOR_ID,
        quantity=2, requested_start=NOW, actor=MASTER, now=NOW,
    ), shop.factory())
    assert task.operation(operation.id).share_of(OPERATOR_ID).quantity == 2
    work = _start(shop, 2)
    *_rest, continued = _hand_in(shop, work, "1")
    assert continued is not None
    # Своя доля (2) сдана — новая работа не начинается, хотя по этапу осталось 3.
    *_rest, last = _hand_in(shop, continued, "1")
    assert last is None
    shop.engine.dispose()


def test_replay_of_the_same_key_returns_the_same_continued_work():
    shop = network_shop()
    work = _start(shop, 1)
    first = _hand_in(shop, work, "2", key="hand-in-1")
    again = _hand_in(shop, work, "2", key="hand-in-1")
    assert again[4] is not None and again[4].id == first[4].id
    shop.engine.dispose()


def test_in_shift_follows_the_shop_calendar_and_the_absences():
    shift = WorkShift(weekdays=(0, 1, 2, 3, 4), start=time(9, 0), finish=time(17, 30))
    tuesday = datetime(2026, 12, 8, 10, 0, tzinfo=SHOP_TZ)
    assert in_shift(tuesday, shift, frozenset())
    assert not in_shift(tuesday.replace(hour=17, minute=45), shift, frozenset())
    assert not in_shift(tuesday.replace(hour=8, minute=59), shift, frozenset())
    assert not in_shift(datetime(2026, 12, 12, 10, 0, tzinfo=SHOP_TZ), shift, frozenset())  # суббота
    assert not in_shift(tuesday, shift, frozenset({date(2026, 12, 8)}))
    assert not in_shift(tuesday, shift, frozenset(), [(date(2026, 12, 7), date(2026, 12, 9))])
    # За 30 минут до конца смены и позже — уже не «в смену» для галочки.
    margin = timedelta(minutes=30)
    assert in_shift(tuesday.replace(hour=16, minute=59), shift, frozenset(), margin=margin)
    assert not in_shift(tuesday.replace(hour=17, minute=0), shift, frozenset(), margin=margin)
    # Наивное время сервера — московское.
    assert in_shift(datetime(2026, 12, 8, 10, 0), shift, frozenset())


def test_retry_with_the_other_tick_after_a_hand_in_returns_that_hand_in_without_a_new_box_number():
    shop = network_shop()
    work = _start(shop, 1)
    first = _hand_in(shop, work, "2", key="w:submit:continue")
    with shop.factory() as uow:
        before = uow.boxes.reserve_number()
    # Ответ потерян, галочку сняли — повтор с ключом «…:stop» отдаёт ту же сдачу и ту же продолженную работу.
    again = submit_and_continue(SubmitWorkCommand(
        session_id=work.id, actor=OPERATOR, now=NOW + timedelta(minutes=6), idempotency_key="w:submit:stop",
        good_quantity=Decimal(2), defect_quantity=Decimal(0), continue_work=False,
    ), shop.factory())
    assert again[1].id == first[1].id and again[2].id == first[2].id
    assert again[4] is not None and again[4].id == first[4].id
    with shop.factory() as uow:
        # Номер коробки повтором не взят: следующий свободный — тот же, что до повтора (резерв выше не записан).
        assert uow.boxes.reserve_number() == before
    shop.engine.dispose()


def test_a_hand_in_with_other_numbers_on_a_handed_in_work_is_refused_and_writes_nothing():
    shop = network_shop()
    work = _start(shop, 1)
    first = _hand_in(shop, work, "4", key="a:submit:continue")
    with shop.factory() as uow:
        before = uow.boxes.reserve_number()
    # Второй планшет со старым окном той же работы: 5 шт вместо 4 — не повтор, а новая сдача; отказ с тем, что уже сдано.
    with pytest.raises(ProductionValidationError, match=r"Работа уже сдана: 4 шт в коробке"):
        submit_and_continue(SubmitWorkCommand(
            session_id=work.id, actor=OPERATOR, now=NOW + timedelta(minutes=7), idempotency_key="b:submit:stop",
            good_quantity=Decimal(5), defect_quantity=Decimal(0),
        ), shop.factory())
    with shop.factory() as uow:
        assert uow.boxes.reserve_number() == before
        assert uow.outputs.for_session(work.id).id == first[2].id
        assert uow.work.current(OPERATOR_ID).id == first[4].id
    shop.engine.dispose()


def test_a_refused_continue_keeps_the_hand_in(monkeypatch):
    shop = network_shop()
    work = _start(shop, 1)

    def refuse(_self, _operation_id):
        raise ProductionValidationError("По этой ПФ выполняется группа резки — используйте карточку группы")

    # Операция попала в группу резки, пока шла работа: продолжать нельзя, но сдача остаётся.
    monkeypatch.setattr(SqlAlchemyCuttingRepository, "assert_standalone", refuse)
    completed, box, _output, _defect, continued = submit_and_continue(SubmitWorkCommand(
        session_id=work.id, actor=OPERATOR, now=NOW + timedelta(minutes=5),
        good_quantity=Decimal(2), defect_quantity=Decimal(0), continue_work=True,
    ), shop.factory())
    assert continued is None and completed.status is WorkStatus.COMPLETED
    assert shop.box(box).quantity == Decimal(2)
    shop.engine.dispose()


def test_calendar_reads_one_day_of_holidays_and_absences():
    shop = network_shop()
    with shop.factory() as uow:
        uow.calendar.replace(frozenset({date(2026, 12, 9)}), (
            Absence(uuid4(), OPERATOR_ID, date(2026, 12, 7), date(2026, 12, 8), "Отгул"),
        ), uow.calendar.shift())
        uow.commit()
    with shop.factory() as uow:
        assert uow.calendar.holiday_on(date(2026, 12, 9)) and not uow.calendar.holiday_on(date(2026, 12, 10))
        assert uow.calendar.absent_on(OPERATOR_ID, date(2026, 12, 8))
        assert not uow.calendar.absent_on(OPERATOR_ID, date(2026, 12, 9))
    shop.engine.dispose()
