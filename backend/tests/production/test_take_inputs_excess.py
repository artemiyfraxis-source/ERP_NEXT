"""Обход 17.12, MYOPS-05 (решение владельца — подтверждает координатор): сдача больше, чем во взятых коробках.

Пока цех пробует, это не отказ, но только с подтверждением в окне (`over_inputs`): без него сервер отказывает с тем,
что лежит в коробках СЕЙЧАС (напарник взял часть, пока окно было открыто; старый клиент). С подтверждением с
единственного входа берётся всё, что в коробках, выход записывается целиком и идёт дальше; недостача — в журнале
(`production.output_recorded`: inputs, unbacked, over_inputs) и в прослеживаемости. Исправление вниз сначала снимает
штуки без входной коробки, вверх — по тому же правилу, что сдача. Отказ всегда — сверх задания, при пустых входных
коробках и у сборки с нехваткой одного из входов."""

from datetime import timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.application import AssignProductionCommand, assign_production
from app.modules.production.domain import ProductionValidationError, link_inputs
from app.modules.production.execution import (
    CorrectBoxCommand,
    ReturnBoxCommand,
    StartWorkCommand,
    SubmitWorkCommand,
    correct_box,
    return_box,
    start_work,
    submit_work,
)
from app.modules.production.api import _execution
from app.modules.production.traceability import (
    BoxStatus,
    InputStage,
    OverInputsRefused,
    ProductionBox,
    WorkInput,
    correction_moves,
    format_box_number,
    take_inputs,
)
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.production.test_network_execution import MASTER, NOW, OPERATOR, _made, _op, _start, network_shop

SECOND_ID = UUID("10000000-0000-0000-0000-000000000003")
SECOND = Actor(id=SECOND_ID, name="Напарник", department="Производство")


def chain(per_unit: Decimal = Decimal(1)):
    """Цепочка из трёх этапов; тираж 5. per_unit — штук этапа 1 на одну штуку этапа 2."""
    return link_inputs((_op(1, "Резка"), _op(2, "Монтаж"), _op(3, "Маркировка")), {2: ((1, per_unit),), 3: ((2, Decimal(1)),)})


def _box(position: int, quantity: str, sequence: int) -> ProductionBox:
    return ProductionBox.create(
        task_id=uuid4(), operation_id=uuid4(), item="КБ1", operation_position=position, operator_id=uuid4(), created_at=NOW,
    ).add_output(Decimal(quantity)).close(format_box_number(sequence), "Оператор", NOW).confirm("Мастер", NOW)


def _hand(shop, work, good: str, *, over: bool = False, key: str | None = None, actor: Actor = OPERATOR):
    _completed, box, output, _defect = submit_work(SubmitWorkCommand(
        session_id=work.id, actor=actor, now=NOW + timedelta(minutes=5),
        good_quantity=Decimal(good), defect_quantity=Decimal(0), over_inputs=over, idempotency_key=key,
    ), shop.factory())
    return box, output


def _fix(shop, box: ProductionBox, output, good: str, *, over: bool = False):
    returned = shop.box(box)
    if returned.status is not BoxStatus.RETURNED:  # после отказа исправления коробка так и осталась возвращённой
        returned = return_box(ReturnBoxCommand(box_id=box.id, expected_version=returned.version, actor=MASTER, now=NOW,
                                               reason="Пересчитать"), shop.factory())
    return correct_box(CorrectBoxCommand(
        box_id=returned.id, expected_version=returned.version, actor=OPERATOR, now=NOW, output_id=output.id,
        good_quantity=Decimal(good), defect_quantity=Decimal(0), over_inputs=over,
    ), shop.factory())


def _audit(shop, event: str) -> list[dict]:
    with Session(shop.engine) as session:
        return [row.details for row in session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event)
                                                       .order_by(AuditEventRow.occurred_at))]


def _net(shop, source: ProductionBox, target: ProductionBox) -> Decimal:
    with shop.factory() as uow:
        _nodes, edges = uow.genealogy.search(target.number)
    return sum((edge.quantity for edge in edges if edge.source == f"box:{source.id}" and edge.target == f"box:{target.id}"), Decimal(0))


def test_take_inputs_refuses_without_confirmation_with_what_is_in_the_boxes_now():
    first, second = _box(1, "20", 104233), _box(1, "17", 104234)
    stage = InputStage(operation_id=uuid4(), position=1, name="Резка")

    with pytest.raises(OverInputsRefused) as refused:
        take_inputs((stage,), (first, second), Decimal(40))
    assert (refused.value.code, refused.value.available, refused.value.requested) == ("over_inputs", Decimal(37), Decimal(40))
    assert take_inputs((stage,), (first, second), Decimal(40), over_inputs=True) == (
        WorkInput(first.id, Decimal(20)), WorkInput(second.id, Decimal(17)))
    assert take_inputs((stage,), (first, second), Decimal(30)) == (WorkInput(first.id, Decimal(20)), WorkInput(second.id, Decimal(10)))


def test_empty_boxes_and_a_short_assembly_input_are_refused_even_with_confirmation():
    empty = _box(1, "5", 104233).reserve(Decimal(5), item="КБ1", previous_position=1).consume(Decimal(5))
    stage = InputStage(operation_id=uuid4(), position=1, name="Резка")
    with pytest.raises(ProductionValidationError, match=r"^Во входных коробках этапа 1 «Резка» ничего не осталось — начните работу с другой коробкой\.$"):
        take_inputs((stage,), (empty,), Decimal(1), over_inputs=True)

    cut_a, cut_b = _box(1, "6", 104233), _box(2, "5", 104234)
    stages = (InputStage(uuid4(), 1, "Нарезка А", Decimal(2)), InputStage(uuid4(), 2, "Нарезка Б", Decimal(1)))
    with pytest.raises(ProductionValidationError, match=r"С этапа 1 «Нарезка А» во входных коробках 6 шт, а на 4 шт нужно 8"):
        take_inputs(stages, (cut_a, cut_b), Decimal(4), over_inputs=True)


def test_without_confirmation_nothing_is_written_and_with_it_stock_traceability_and_journal_stay_true():
    shop = network_shop(chain())
    cut = _made(shop, 1, "4")
    work = _start(shop, 2, cut)

    with pytest.raises(OverInputsRefused) as refused:
        _hand(shop, work, "5")
    assert (refused.value.available, refused.value.requested) == (Decimal(4), Decimal(5))
    with pytest.raises(ProductionValidationError, match=r"Больше, чем в задании: уже сдано 0 из 5, осталось 5\."):
        _hand(shop, work, "6", over=True)
    assert shop.box(cut).available == Decimal(4)

    mounted, output = _hand(shop, work, "5", over=True)

    taken = shop.box(cut)
    assert (taken.consumed, taken.available, taken.status) == (Decimal(4), Decimal(0), BoxStatus.CONSUMED)
    assert (mounted.quantity, output.good_quantity) == (Decimal(5), Decimal(5))
    assert _net(shop, cut, mounted) == Decimal(4)
    with shop.factory() as uow:
        assert uow.outputs.total_for_operation(shop.operation(1).id) == Decimal(4)
        assert uow.outputs.total_for_operation(shop.operation(2).id) == Decimal(5)
    recorded = _audit(shop, "production.output_recorded")[-1]
    assert (recorded["inputs"], recorded["unbacked"], recorded["over_inputs"]) == ({str(cut.id): "4"}, "1", True)

    # Следующий этап берёт коробку целиком и сдаёт все 5 — из коробки, без недостачи и без подтверждения.
    marked, _ = _hand(shop, _start(shop, 3, mounted), "5")
    assert (shop.box(mounted).consumed, shop.box(mounted).status, marked.quantity) == (Decimal(5), BoxStatus.CONSUMED, Decimal(5))
    assert _audit(shop, "production.output_recorded")[-1]["unbacked"] == "0"
    shop.engine.dispose()


def test_two_operators_on_one_box_the_second_is_refused_with_the_current_quantity():
    shop = network_shop(chain())
    with sessionmaker(bind=shop.engine, class_=Session)() as session:
        session.add(IdentityUserRow(id=SECOND_ID, login="second", email="second@example.test", name="Напарник",
                                    department="Производство", role="staff", site="ЦАР", active=True, shop_worker=True))
        session.commit()
    task = shop.task
    operation = shop.operation(2)
    assign_production(AssignProductionCommand(
        task_id=task.id, expected_version=task.version, operation_id=operation.id,
        operator_ids=(OPERATOR.id, SECOND_ID), requested_start=NOW, actor=MASTER, now=NOW,
    ), shop.factory())
    cut = _made(shop, 1, "4")
    first = _start(shop, 2, cut)
    second = start_work(StartWorkCommand(task_id=task.id, operation_id=operation.id, box_numbers=(cut.number,),
                                         actor=SECOND, now=NOW), shop.factory())

    _hand(shop, first, "2")
    # Окно напарника всё ещё показывает 4 в коробке: он сдаёт 3 — отказ с тем, что в коробке сейчас (2), ничего не записано.
    with pytest.raises(OverInputsRefused) as refused:
        _hand(shop, second, "3", actor=SECOND)
    assert (refused.value.available, refused.value.requested) == (Decimal(2), Decimal(3))
    assert shop.box(cut).available == Decimal(2)

    box, _output = _hand(shop, second, "3", over=True, actor=SECOND)
    assert (shop.box(cut).available, _net(shop, cut, box)) == (Decimal(0), Decimal(2))
    assert _audit(shop, "production.output_recorded")[-1]["unbacked"] == "1"
    shop.engine.dispose()


def test_correction_down_cancels_unbacked_pieces_first_and_up_follows_the_hand_in_rule():
    shop = network_shop(chain())
    cut = _made(shop, 1, "4")
    mounted, output = _hand(shop, _start(shop, 2, cut), "5", over=True)

    # 5 → 4: снимается штука без входной коробки; в коробку входа не возвращается ничего (её там не было).
    mounted, output, _ = _fix(shop, mounted, output, "4")
    assert (shop.box(cut).consumed, shop.box(cut).available) == (Decimal(4), Decimal(0))
    assert _net(shop, cut, mounted) == Decimal(4)
    assert _audit(shop, "production.box_corrected")[-1]["unbacked"] == "0"

    # 4 → 3: недостачи нет — одна штука возвращается в коробку входа, её можно взять снова.
    mounted, output, _ = _fix(shop, mounted, output, "3")
    assert (shop.box(cut).available, _net(shop, cut, mounted)) == (Decimal(1), Decimal(3))

    # 3 → 5: в коробке 1, добавляют 2 — без подтверждения отказ с тем, что в коробке сейчас, ничего не тронуто.
    with pytest.raises(OverInputsRefused) as refused:
        _fix(shop, mounted, output, "5")
    assert (refused.value.available, refused.value.requested) == (Decimal(1), Decimal(2))
    assert shop.box(cut).available == Decimal(1)
    mounted, output, _ = _fix(shop, mounted, output, "5", over=True)
    assert (shop.box(cut).available, shop.box(cut).status, _net(shop, cut, mounted)) == (Decimal(0), BoxStatus.CONSUMED, Decimal(4))
    corrected = _audit(shop, "production.box_corrected")[-1]
    assert (corrected["unbacked"], corrected["over_inputs"]) == ("1", True)
    shop.engine.dispose()


def test_correction_moves_cancel_unbacked_before_giving_back():
    source = _box(1, "37", 104233)
    stage = InputStage(uuid4(), 1, "Резка")
    taken = (WorkInput(source.id, Decimal(37)),)
    assert correction_moves((stage,), taken, {source.id: source}, Decimal(-3), before=Decimal(40)) == ()
    assert correction_moves((stage,), taken, {source.id: source}, Decimal(-5), before=Decimal(40)) == (WorkInput(source.id, Decimal(2)),)
    # Прежние записи без недостачи — как раньше: всё уменьшение возвращается в коробку.
    assert correction_moves((stage,), taken, {source.id: source}, Decimal(-3), before=Decimal(37)) == (WorkInput(source.id, Decimal(3)),)


def test_per_unit_above_one_counts_the_shortfall_in_output_pieces():
    shop = network_shop(chain(Decimal(2)))
    cut = _made(shop, 1, "7")
    work = _start(shop, 2, cut)

    with pytest.raises(OverInputsRefused) as refused:
        _hand(shop, work, "4")
    # В штуках выхода: 7 шт входа по 2 на одну — 3,5 шт выхода.
    assert (refused.value.available, refused.value.requested) == (Decimal("3.5"), Decimal(4))
    mounted, _output = _hand(shop, work, "4", over=True)
    assert (shop.box(cut).available, _net(shop, cut, mounted)) == (Decimal(0), Decimal(7))
    assert _audit(shop, "production.output_recorded")[-1]["unbacked"] == "0.5"
    shop.engine.dispose()


def test_a_replay_of_a_confirmed_hand_in_returns_the_same_output_and_takes_nothing_twice():
    shop = network_shop(chain())
    cut = _made(shop, 1, "4")
    work = _start(shop, 2, cut)
    with pytest.raises(OverInputsRefused):
        _hand(shop, work, "5", key="k-1")  # отказ ничего не записал: тот же ключ с подтверждением — новая сдача

    box, output = _hand(shop, work, "5", over=True, key="k-1")
    again_box, again_output = _hand(shop, work, "5", over=True, key="k-1")
    stale_box, stale_output = _hand(shop, work, "5", key="k-1")

    assert again_output.id == stale_output.id == output.id
    assert again_box.id == stale_box.id == box.id
    assert (shop.box(cut).consumed, _net(shop, cut, box)) == (Decimal(4), Decimal(4))
    assert len(_audit(shop, "production.output_recorded")) == 2  # этап 1 и одна сдача этапа 2
    shop.engine.dispose()


def test_api_returns_the_refusal_parsed_with_its_code_and_the_message_for_plain_text_clients():
    stage = InputStage(operation_id=uuid4(), position=1, name="Резка")
    with pytest.raises(HTTPException) as answer:
        _execution(lambda: take_inputs((stage,), (_box(1, "37", 104233),), Decimal(40)))
    assert answer.value.status_code == 422
    detail = answer.value.detail
    assert {key: detail[key] for key in ("code", "available", "requested")} == {"code": "over_inputs", "available": "37", "requested": "40"}
    assert detail["message"].startswith("Во входных коробках сейчас 37 шт")
    # Прочие отказы — как раньше, строкой.
    with pytest.raises(HTTPException) as other:
        _execution(lambda: take_inputs((stage,), (), Decimal(1), over_inputs=True))
    assert isinstance(other.value.detail, str)


def test_correction_up_with_empty_input_boxes_is_refused_even_with_confirmation_like_the_hand_in():
    shop = network_shop(chain())
    cut = _made(shop, 1, "4")
    mounted, output = _hand(shop, _start(shop, 2, cut), "4")
    assert shop.box(cut).available == Decimal(0)

    with pytest.raises(ProductionValidationError, match=r"^Во входных коробках этапа 1 «Резка» ничего не осталось") as refused:
        _fix(shop, mounted, output, "5", over=True)
    assert not isinstance(refused.value, OverInputsRefused)  # подтверждение тут не поможет — окно галочку не покажет
    assert (shop.box(mounted).quantity, _net(shop, cut, mounted)) == (Decimal(4), Decimal(4))
    shop.engine.dispose()
