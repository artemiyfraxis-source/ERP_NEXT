"""Откат теста и закрытие задания (0239): откат «Выполнено» снимает момент, автора и основание закрытия, откат
«Вернуть в работу» возвращает их из журнала действий — CHECK базы не нарушается."""

from decimal import Decimal

from app.modules.production.application import SetTaskDoneCommand, set_task_done
from app.modules.production.domain import FinishBasis, ProductionStatus
from app.modules.production.infrastructure import ProductionTaskRow
from tests.workflows.test_test_rollback import MASTER, OWNER, _event, at, shop  # noqa: F401 — фикстура


def _close(shop, by, when, basis=FinishBasis.STAGES):
    """«Выполнено» с записью в журнал, как set_task_done (сдача этапов здесь не моделируется)."""
    with shop.factory() as uow:
        task = uow.production.get(shop.task.id)
        uow.production.add(task.complete(Decimal(1), Decimal(1), basis=basis, at=when, by=by.name))
        uow.commit()
    _event(shop, "production.done", shop.task.id, by, when, done="10", required="10", basis=basis.value)


def _closure(row: ProductionTaskRow):
    return row.status, row.finished_at, row.finished_by, row.finish_basis


def test_rolling_back_a_tester_done_clears_the_closure(shop):
    _close(shop, OWNER, at(10, 30))

    text, code = shop.rollback(apply=True, employee=None)

    assert code == 0, text
    assert "«Выполнено» → снова «Запущено»" in text
    assert _closure(shop.rows(ProductionTaskRow)[0]) == (ProductionStatus.RUNNING.value, None, None, None)


def test_rolling_back_a_tester_reopen_restores_the_closure_from_the_journal(shop):
    _close(shop, MASTER, at(9, 50))
    version = shop.rows(ProductionTaskRow)[0].version
    set_task_done(SetTaskDoneCommand(shop.task.id, version, False, OWNER, at(10, 30)), shop.factory())
    assert _closure(shop.rows(ProductionTaskRow)[0]) == (ProductionStatus.RUNNING.value, None, None, None)

    text, code = shop.rollback(apply=True, employee=None)

    assert code == 0, text
    assert "«Запущено» → снова «Выполнено»" in text
    assert _closure(shop.rows(ProductionTaskRow)[0]) == (ProductionStatus.DONE.value, at(9, 50), MASTER.name, "stages")


def _close_short(shop, by, when, short):
    """«Выполнено» с недостачей (0263), как set_task_done с подтверждённым числом."""
    with shop.factory() as uow:
        task = uow.production.get(shop.task.id)
        quantity = Decimal(task.quantity)
        uow.production.add(task.complete(quantity - short, quantity, basis=FinishBasis.STAGES, at=when, by=by.name, short=short))
        uow.commit()
    _event(shop, "production.done", shop.task.id, by, when, done=str(quantity - short), required=str(quantity),
           basis="stages", short=short)


def test_rollback_clears_and_restores_the_shortfall_with_the_closure(shop):
    _close_short(shop, MASTER, at(9, 50), 2)
    version = shop.rows(ProductionTaskRow)[0].version
    set_task_done(SetTaskDoneCommand(shop.task.id, version, False, OWNER, at(10, 30)), shop.factory())
    assert shop.rows(ProductionTaskRow)[0].finished_short == 0

    text, code = shop.rollback(apply=True, employee=None)

    assert code == 0, text
    row = shop.rows(ProductionTaskRow)[0]
    assert (_closure(row), row.finished_short) == ((ProductionStatus.DONE.value, at(9, 50), MASTER.name, "stages"), 2)


def test_rolling_back_a_tester_short_close_clears_the_shortfall(shop):
    _close_short(shop, OWNER, at(10, 30), 1)

    text, code = shop.rollback(apply=True, employee=None)

    assert code == 0, text
    row = shop.rows(ProductionTaskRow)[0]
    assert (_closure(row), row.finished_short) == ((ProductionStatus.RUNNING.value, None, None, None), 0)


def _top_up(shop, quantity: int, when, key: str = "pz-topup"):
    """Задание-добор по той же КБ (как «Запустить» мастера на недостачу)."""
    from app.modules.production.application import LaunchProductionCommand, launch_production
    from app.modules.production.domain import ProductionOperation

    operations = (ProductionOperation.create(position=1, code="ASSEMBLY", stage="Сборка", description="",
                                             seconds_per_unit=Decimal(10), setup_seconds=Decimal(0), quantity=quantity),)
    return launch_production(LaunchProductionCommand(
        idempotency_key=key, project="180К.11", item="КБ1", name="Жгут", quantity=quantity,
        fulfillment_request_id=None, deadline=None, operations=operations, actor=MASTER, now=when, kb_run=10,
    ), shop.factory())


def test_rolling_back_a_tester_short_close_refuses_while_its_top_up_is_launched(shop):
    """PB-2a-B2 п. 5: снятое «Выполнено» с недостачей снова заняло бы тираж КБ, а недостачу уже запустили добором."""
    from app.modules.production.application import SetProductionCancelledCommand, set_production_cancelled

    _close_short(shop, OWNER, at(10, 30), 3)
    top_up = _top_up(shop, 3, at(10, 40))

    text, code = shop.rollback(apply=True, employee=None)

    assert code == 1, text
    assert (f"после него по 180К.11 КБ1 запущено {top_up.number} — вместе они заняли бы ещё 3 шт тиража КБ; "
            "сначала отмените задание-добор") in text
    row = next(item for item in shop.rows(ProductionTaskRow) if item.id == shop.task.id)
    assert (row.status, row.finished_short) == (ProductionStatus.DONE.value, 3)  # ничего не тронуто

    # Добор отменён (мастером, не тестом) — откат проходит: запущено снова 10 из 10.
    set_production_cancelled(SetProductionCancelledCommand(top_up.id, top_up.version, True, MASTER, at(11)), shop.factory())
    text, code = shop.rollback(apply=True, employee=None)
    assert code == 0, text
    row = next(item for item in shop.rows(ProductionTaskRow) if item.id == shop.task.id)
    assert (row.status, row.finished_short) == (ProductionStatus.RUNNING.value, 0)
