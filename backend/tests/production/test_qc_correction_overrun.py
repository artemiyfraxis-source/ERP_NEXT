"""«Исправить решение»: списанное сняли, а замена уже запущена — КБ на штуку больше тиража (28.12.2026).

Исправление проходит как прежде, но ответ говорит, насколько запущено больше тиража и каким заданием, и то же остаётся в
журнале. Число — то же, что у предела запуска и доски (`launchable.launch_facts`). Команды настоящие: сдача, приёмка ОТК,
«Списание», запуск замены, исправление."""

from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.production.application import launch_production
from app.shared.clock import shop_now
from app.shared.persistence import AuditEventRow
from app.workflows import qc_items_api
from tests.production.test_kb_run_limit import _command
from tests.production.test_launch_written_off import KB, PROJECT, Shop, file_api, shop  # noqa: F401 — фикстуры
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
    return {key: details[key] for key in ("launched", "run", "scrapped", "over_run", "replacements") if key in details}


def _number(shop, task):  # noqa: F811
    return _listed(shop.client)[task["id"]]["number"]


@pytest.mark.parametrize("disposition", [REWORK, AS_IS])
def test_a_correction_after_the_replacement_was_launched_says_how_much_is_over_the_run(shop, disposition):  # noqa: F811
    inspection = shop.write_off(shop.launch(5), 4, 1)
    _clock(1)
    replacement = _number(shop, shop.launch(1))
    _clock(2)

    overrun = _correct(shop, inspection, disposition)

    assert overrun == {"launched": 6, "written_off": 0, "run": 5, "over": 1, "replacements": [replacement], "text": (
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


def test_the_warning_counts_the_other_write_offs_in_the_words_of_the_launch_refusal(shop):  # noqa: F811
    """Списаны две штуки двумя решениями, замена на обе; исправили одно: вторая всё ещё списана — и окно, и отказ запуска
    говорят «запущено 7 из 5 шт, списано ОТК 1»."""
    task = shop.launch(5)
    first = shop.write_off(task, 2, 1)
    shop.write_off(task, 1, 1)
    _clock(1)
    replacement = _number(shop, shop.launch(2))

    overrun = _correct(shop, first, REWORK)

    words = "запущено 7 из 5 шт, списано ОТК 1"
    assert overrun["text"] == f"По {KB} теперь {words} — на 1 больше тиража: замена уже запущена ({replacement})"
    assert (overrun["launched"], overrun["written_off"], overrun["run"], overrun["over"]) == (7, 1, 5, 1)
    assert _journal(shop) == {"launched": 7, "run": 5, "scrapped": 1, "over_run": 1, "replacements": replacement}
    refused = shop.try_launch(1)
    assert refused.status_code == 409 and f"уже {words} — запускать больше нечего" in refused.json()["detail"]


@pytest.mark.parametrize("stocked, over", [(0, 2), (7, None)], ids=["исправление добавило", "не добавило"])
def test_a_kb_already_over_its_run_is_warned_only_by_what_the_correction_adds(shop, stocked, over):  # noqa: F811
    """Старые данные: по КБ на 5 запущено 5 и 2 без сверки с тиражом, одна списана. Исправление возвращает её в счёт — 7 из 5,
    замены нет. Склад ГП принял все 7 — списанное и так тираж не освобождало, исправление ничего не добавило."""
    task = shop.launch(5)
    launch_production(_command(2, None, project=PROJECT, item=KB), shop.uow())
    _clock(1)
    inspection = shop.write_off(task, 4, 1)
    if stocked:
        shop.stock(stocked)

    overrun = _correct(shop, inspection, REWORK)

    if over is None:
        assert overrun is None and _journal(shop) == {}
    else:
        assert (overrun["over"], overrun["replacements"]) == (over, [])
        assert overrun["text"] == f"По {KB} теперь запущено 7 из 5 шт — на 2 больше тиража"


def test_a_broken_read_of_the_run_never_stops_the_correction(shop, monkeypatch, caplog):  # noqa: F811
    """Тираж читают из всех техкарт и карточек: сломанная чужая карта — запись в журнале ошибок, а решение исправлено."""
    inspection = shop.write_off(shop.launch(5), 4, 1)
    shop.launch(1)

    def broken(*_args):
        raise ValueError("карта 999К.1 не читается")

    monkeypatch.setattr(qc_items_api, "_kb_run", broken)

    assert _correct(shop, inspection, REWORK) is None
    assert _journal(shop) == {}
    assert "решение по браку исправляется без сверки с тиражом" in caplog.text and "999К.1" in caplog.text
    with shop.uow() as uow:
        assert uow.qc.decision_for(UUID(inspection)).disposition.value == REWORK
