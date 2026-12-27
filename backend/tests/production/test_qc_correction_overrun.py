"""«Исправить решение»: списанное сняли, а замена уже запущена — КБ на штуку больше тиража (28.12.2026).

Исправление проходит как прежде, но ответ говорит, насколько запущено больше тиража и каким заданием, и то же остаётся в
журнале. Число — то же, что у предела запуска и доски (`launchable.launch_facts`). Команды настоящие: сдача, приёмка ОТК,
«Списание», запуск замены, исправление."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.main import app
from app.shared.clock import shop_now
from app.shared.persistence import AuditEventRow
from tests.production.test_launch_written_off import KB, Shop, file_api, shop  # noqa: F401 — фикстуры
from tests.production.test_stage_after_defects import _listed
from tests.production.test_walk_execution_facts import _as_master
from tests.workflows.test_coax_vswr_api import NOW, _as

REWORK, SCRAP, AS_IS = "Доработка", "Списание", "Использовать как есть"


def _clock(hours):
    app.dependency_overrides[shop_now] = lambda: NOW + timedelta(hours=hours)


def _correct(shop, inspection, disposition):  # noqa: F811
    _as({"production": "edit"}, name="Мастер")
    answer = shop.client.post(f"/api/production/qc/rejections/{inspection}/replace-decision", json={
        "disposition": disposition, "act_reference": "Акт 2", "version": shop.version(inspection)})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["decision"]["disposition"] == disposition
    return body["overrun"]


def _journal(shop):  # noqa: F811
    """Детали записи об исправлении: только ключи о превышении тиража."""
    with shop.uow() as uow:
        (details,) = uow.session.scalars(select(AuditEventRow.details).where(
            AuditEventRow.event_type == "production.qc_rejection_replaced"))
    return {key: details[key] for key in ("launched", "run", "over_run", "replacements") if key in details}


def _number(shop, task):  # noqa: F811
    return _listed(shop.client)[task["id"]]["number"]


@pytest.mark.parametrize("disposition", [REWORK, AS_IS])
def test_a_correction_after_the_replacement_was_launched_says_how_much_is_over_the_run(shop, disposition):  # noqa: F811
    inspection = shop.write_off(shop.launch(5), 4, 1)
    _clock(1)
    replacement = _number(shop, shop.launch(1))
    _clock(2)

    overrun = _correct(shop, inspection, disposition)

    assert overrun == {"launched": 6, "run": 5, "over": 1, "replacements": [replacement], "text": (
        f"По {KB} теперь запущено 6 из 5 шт — на 1 больше тиража: замена уже запущена ({replacement})")}
    assert _journal(shop) == {"launched": 6, "run": 5, "over_run": 1, "replacements": replacement}
    assert shop.try_launch(1).status_code == 409


@pytest.mark.parametrize("disposition", [REWORK, AS_IS])
def test_a_correction_before_a_replacement_or_after_it_was_cancelled_says_nothing(shop, disposition):  # noqa: F811
    inspection = shop.write_off(shop.launch(5), 4, 1)
    if disposition == AS_IS:
        task = shop.launch(1)
        _as_master()
        cancelled = shop.client.post(f"/api/production/tasks/{task['id']}/cancel", json={"version": task["version"], "cancelled": True})
        assert cancelled.status_code == 200, cancelled.text

    assert _correct(shop, inspection, disposition) is None
    assert _journal(shop) == {}


def test_only_the_jobs_launched_after_the_write_off_are_named_the_replacement(file_api):  # noqa: F811
    """Тираж 7: запущено 5 и 2, списаны 2 из пяти, замена — 1 шт: после исправления 8 из 7, а задание на 2 — не замена."""
    shop = Shop(*file_api, run=7)
    first = shop.launch(5)
    shop.launch(2)
    _clock(1)
    inspection = shop.write_off(first, 3, 2)
    _clock(2)
    replacement = _number(shop, shop.launch(1))

    overrun = _correct(shop, inspection, REWORK)

    assert (overrun["launched"], overrun["run"], overrun["over"], overrun["replacements"]) == (8, 7, 1, [replacement])


def test_a_write_off_or_a_run_that_still_has_room_says_nothing(shop):  # noqa: F811
    """Другое направление остаток только освобождает; тираж подняли до исправления — замена в него помещается."""
    inspection = shop.write_off(shop.launch(5), 4, 1)
    shop.launch(1)
    shop.set_run(6)
    assert _correct(shop, inspection, REWORK) is None
    shop.set_run(5)
    assert _correct(shop, inspection, SCRAP) is None
