"""«Мои задания»: ожидание входа называет то, что монтажник видит в очереди (проход 17.12, MYOPS-15): входная операция в группе
резки — «ждёт группу «Резка кабеля · РЗ-0001»», ПФ — «ждёт ПФ N «…»», слова «этап» нет."""

from decimal import Decimal
from uuid import uuid4

from app.modules.production.api import _readiness as readiness
from app.modules.production.domain import link_inputs
from tests.production.test_api import production_api  # noqa: F401 — фикстура
from tests.production.test_my_readiness import _launch
from tests.production.test_network_execution import _op
from app.main import app


def _task(operator_id):
    operations = link_inputs((_op(1, "Нарезанный и разделанный кабель"), _op(2, "Сборка")), {2: ((1, Decimal(1)),)})
    task = _launch(app.state.production_uow_factory, operator_id, "grp-1", operations)
    cut, build = sorted(task.operations, key=lambda item: item.position)
    return task, cut, build


def test_input_in_a_cutting_group_is_named_by_the_group(production_api):  # noqa: F811
    _, operator_id = production_api
    task, cut, build = _task(operator_id)
    progress = {str(cut.id): {"fact": {"good": "0"}, "required_quantity": "5"}}

    waiting = readiness(task, build, (), "не начата", progress, {cut.id: "Резка кабеля · РЗ-0001"})

    assert waiting["text"] == "ждёт группу «Резка кабеля · РЗ-0001»: сдано 0 из 5"
    assert "этап" not in waiting["text"]


def test_input_pf_is_named_pf_with_its_number(production_api):  # noqa: F811
    _, operator_id = production_api
    task, cut, build = _task(operator_id)
    progress = {str(cut.id): {"fact": {"good": "2"}, "required_quantity": "5"}}

    waiting = readiness(task, build, (), "не начата", progress, {uuid4(): "Резка кабеля · РЗ-0009"})

    assert waiting["text"] == "ждёт ПФ 1 «Нарезанный и разделанный кабель»: сдано 2 из 5, не хватает 3 шт"
