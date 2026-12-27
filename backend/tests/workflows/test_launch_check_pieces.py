"""Деталь проверки ВАЦ (мера, перемычка) — не изделие задания: сколько бы её ни браковали, остаток к запуску тот же."""

from uuid import uuid4

from app.main import app
from app.modules.production.application import launch_production
from app.modules.production.launchable import NOTHING_LOST, launch_facts, launched_quantity
from tests.production.test_kb_run_limit import _command
from tests.workflows.test_vna_bench_api import capture, env, production_api, tokens_api  # noqa: F401 — фикстуры
from tests.workflows.test_vna_bench_checks import begin, check_of, measuring, press  # noqa: F401


def _launched():
    with app.state.production_uow_factory() as uow:
        tasks = uow.production.list(limit=10_000)
        assert tasks and launch_facts(uow, tasks) is NOTHING_LOST
        return launched_quantity(tasks, launch_facts(uow, tasks))


def test_a_failed_check_piece_frees_nothing(measuring):  # noqa: F811
    launch_production(_command(5, 5, key=f"check-{uuid4()}"), app.state.production_uow_factory())
    before = _launched()
    begin(measuring)
    press(measuring, wrong={"thru"})
    assert check_of(measuring)["status"] == "failed"
    assert _launched() == before
