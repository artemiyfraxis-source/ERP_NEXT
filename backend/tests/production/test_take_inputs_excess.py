"""Обход 17.12, MYOPS-05 (решение владельца — подтверждает координатор): сдача больше, чем во взятых коробках.

Пока цех пробует, это не отказ: с единственного входа берётся всё, что лежит в коробках, выход записывается целиком и
идёт дальше; недостача видна в прослеживаемости (рёбра расхода меньше выхода). Отказ — сверх задания (execution.py),
когда во входных коробках не осталось ничего и у сборки с нехваткой одного из входов."""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.modules.production.domain import ProductionValidationError, link_inputs
from app.modules.production.traceability import BoxStatus, InputStage, ProductionBox, WorkInput, format_box_number, take_inputs
from tests.production.test_network_execution import NOW, _made, _op, _start, _submit, network_shop


def chain():
    """Цепочка из трёх этапов по штуке на изделие; тираж 5."""
    return link_inputs((_op(1, "Резка"), _op(2, "Монтаж"), _op(3, "Маркировка")), {2: ((1, Decimal(1)),), 3: ((2, Decimal(1)),)})


def _box(position: int, quantity: str, sequence: int) -> ProductionBox:
    return ProductionBox.create(
        task_id=uuid4(), operation_id=uuid4(), item="КБ1", operation_position=position, operator_id=uuid4(), created_at=NOW,
    ).add_output(Decimal(quantity)).close(format_box_number(sequence), "Оператор", NOW).confirm("Мастер", NOW)


def test_single_input_takes_what_the_boxes_hold_instead_of_refusing():
    first, second = _box(1, "20", 104233), _box(1, "17", 104234)
    stage = InputStage(operation_id=uuid4(), position=1, name="Резка")

    assert take_inputs((stage,), (first, second), Decimal(40)) == (WorkInput(first.id, Decimal(20)), WorkInput(second.id, Decimal(17)))
    assert take_inputs((stage,), (first, second), Decimal(30)) == (WorkInput(first.id, Decimal(20)), WorkInput(second.id, Decimal(10)))


def test_single_input_with_empty_boxes_is_still_refused_in_polite_words():
    empty = _box(1, "5", 104233)
    empty = empty.reserve(Decimal(5), item="КБ1", previous_position=1).consume(Decimal(5))
    stage = InputStage(operation_id=uuid4(), position=1, name="Резка")

    with pytest.raises(ProductionValidationError, match=r"^Во входных коробках этапа 1 «Резка» ничего не осталось — начните работу с другой коробкой\.$"):
        take_inputs((stage,), (empty,), Decimal(1))


def test_assembly_short_on_one_input_is_still_refused_whole():
    cut_a, cut_b = _box(1, "6", 104233), _box(2, "5", 104234)
    stages = (InputStage(uuid4(), 1, "Нарезка А", Decimal(2)), InputStage(uuid4(), 2, "Нарезка Б", Decimal(1)))

    with pytest.raises(ProductionValidationError, match=r"С этапа 1 «Нарезка А» во входных коробках 6 шт, а на 4 шт нужно 8"):
        take_inputs(stages, (cut_a, cut_b), Decimal(4))


def test_handing_in_more_than_the_box_holds_keeps_stock_and_traceability_true():
    shop = network_shop(chain())
    cut = _made(shop, 1, "4")
    work = _start(shop, 2, cut)

    # Больше задания — отказ, как прежде (execution.py), ничего не записано.
    with pytest.raises(ProductionValidationError, match=r"Больше, чем в задании: уже сдано 0 из 5, осталось 5\."):
        _submit(shop, work, "6")
    assert shop.box(cut).available == Decimal(4)

    mounted, output = _submit(shop, work, "5")

    # Коробка входа: всё, что в ней было, взято, она израсходована — не «минус», не остаток.
    taken = shop.box(cut)
    assert (taken.consumed, taken.available, taken.status) == (Decimal(4), Decimal(0), BoxStatus.CONSUMED)
    # Выход — сданное число целиком; прослеживаемость честная: из коробки входа 4 шт, 1 шт — без входной коробки.
    assert (mounted.quantity, output.good_quantity) == (Decimal(5), Decimal(5))
    with shop.factory() as uow:
        _nodes, edges = uow.genealogy.search(mounted.number)
        assert uow.outputs.total_for_operation(shop.operation(1).id) == Decimal(4)
        assert uow.outputs.total_for_operation(shop.operation(2).id) == Decimal(5)
    into = [(edge.source, edge.quantity) for edge in edges if edge.target == f"box:{mounted.id}"]
    assert into == [(f"box:{cut.id}", Decimal(4))]

    # Следующий этап берёт коробку целиком (5 шт) и сдаёт все 5 — из коробки, без недостачи.
    marked, _ = _submit(shop, _start(shop, 3, mounted), "5")
    assert (shop.box(mounted).consumed, shop.box(mounted).status) == (Decimal(5), BoxStatus.CONSUMED)
    assert marked.quantity == Decimal(5)
    with shop.factory() as uow:
        assert uow.outputs.total_for_operation(shop.operation(3).id) == Decimal(5)
    # Этап 2 сдан целиком — ещё одна сдача сверх задания отклоняется.
    with pytest.raises(ProductionValidationError, match=r"уже сдано 5 из 5, осталось 0\."):
        _submit(shop, _start(shop, 2, _made(shop, 1, "1")), "1")
    shop.engine.dispose()
