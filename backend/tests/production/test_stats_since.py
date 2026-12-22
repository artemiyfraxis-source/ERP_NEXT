"""Учёт статистики с 04.12.2026 (владелец, 03.12.2026): пробный период в «Норме и факте», сводке «факт / норма» и отчёте
простоев не считается. Сырые журналы не трогаются — режется только период чтения."""

from datetime import datetime

from app.main import app
from app.modules.production.norm_fact import STATS_SINCE
from app.shared.clock import SHOP_TZ, shop_now
from tests.production.test_api import MASTER_ID, _as, production_api  # noqa: F401 — фикстура
from tests.production.test_norm_fact import _as_operator
from tests.production.test_work_time_log import _assigned_task

BEFORE, AFTER = (2026, 12, 3), (2026, 12, 4)


def _now(day: tuple[int, int, int], hour: int, minute: int = 0) -> None:
    app.dependency_overrides[shop_now] = lambda: datetime(*day, hour, minute)


def _work(client, task, day, minutes=30, good="10"):
    operation = task["operations"][0]
    _now(day, 10)
    started = client.post(f"/api/production/tasks/{task['id']}/operations/{operation['id']}/work/start", json={})
    assert started.status_code == 200, started.text
    _now(day, 10, minutes)
    submitted = client.post(f"/api/production/work/{started.json()['session']['id']}/submit", json={"good_quantity": good})
    assert submitted.status_code == 200, submitted.text


def _two_days(client, operator_id):
    before = _assigned_task(client, operator_id, key="stats-before", project="П3-0001")
    after = _assigned_task(client, operator_id, key="stats-after", project="П3-0002")
    _as_operator(operator_id)
    _work(client, before, BEFORE)
    _work(client, after, AFTER, minutes=40)


def test_cutoff_constant_is_the_fourth_of_december_shop_time():
    assert (STATS_SINCE.year, STATS_SINCE.month, STATS_SINCE.day, STATS_SINCE.hour) == (2026, 12, 4, 0)
    assert STATS_SINCE.tzinfo is SHOP_TZ and STATS_SINCE.utcoffset().total_seconds() == 3600   # Берлин зимой UTC+1


def test_norm_fact_counts_only_facts_since_the_cutoff(production_api):
    client, operator_id = production_api
    _two_days(client, operator_id)

    body = client.get("/api/production/norm-fact", params={"date_from": "2026-12-01", "date_to": "2026-12-05"}).json()
    assert body["counted_since"] == "2026-12-04"
    assert [fact["project"] for fact in body["facts"]] == ["П3-0002"]

    trial = client.get("/api/production/norm-fact", params={"date_from": "2026-11-20", "date_to": "2026-12-03"}).json()
    assert trial["counted_since"] == "2026-12-04"
    assert trial["facts"] == [] and trial["templates"] == [] and trial["operators"] == []


def test_work_time_summary_counts_only_finishes_since_the_cutoff(production_api):
    client, operator_id = production_api
    _two_days(client, operator_id)

    body = client.get("/api/production/work-time/summary", params={"date_from": "2026-12-01", "date_to": "2026-12-05"}).json()
    assert body["counted_since"] == "2026-12-04"
    assert [row["finishes"] for row in body["rows"]] == [1] and body["rows"][0]["actual_seconds"] == 40 * 60

    trial = client.get("/api/production/work-time/summary", params={"date_from": "2026-12-01", "date_to": "2026-12-03"}).json()
    assert trial["counted_since"] == "2026-12-04" and trial["rows"] == []


def test_downtime_report_counts_only_the_part_since_the_cutoff(production_api):
    client, operator_id = production_api
    before = _assigned_task(client, operator_id, key="stop-before", project="П3-0001")
    after = _assigned_task(client, operator_id, key="stop-after", project="П3-0002")
    _as(MASTER_ID, "Мастер", {"foreman"}, {"production": "edit", "myops": "edit"})
    behalf = {"on_behalf_of": str(operator_id)}
    for task, day in ((before, BEFORE), (after, AFTER)):
        _now(day, 9)
        started = client.post("/api/production/downtime", params=behalf, json={"task_id": task["id"], "reason": "no_material"})
        assert started.status_code == 200, started.text
        _now(day, 10)
        assert client.post(f"/api/production/downtime/{started.json()['downtime']['id']}/stop", params=behalf).status_code == 200

    params = {"date_from": "2026-12-01", "date_to": "2026-12-05", "by": "operator"}
    body = client.get("/api/production/downtime/report", params=params).json()
    assert body["counted_since"] == "2026-12-04"
    assert (body["total_count"], body["total_seconds"]) == (1, 3600)
    assert [entry["task_number"] for entry in body["entries"]] == [after["number"]]

    trial = client.get("/api/production/downtime/report", params={**params, "date_to": "2026-12-03"}).json()
    assert trial["counted_since"] == "2026-12-04"
    assert trial["rows"] == [] and trial["entries"] == [] and trial["total_seconds"] == 0 and trial["work_seconds"] == 0
