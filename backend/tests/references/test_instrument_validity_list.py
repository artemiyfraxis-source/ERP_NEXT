"""Список «Средства измерений»: статус выводится сервером из даты (московской, включительно), исчерпанный ресурс виден в списке."""

from sqlalchemy import event
from sqlalchemy.engine import Engine

from tests.production.test_instrument_catalog_cutover import baseline, database, config  # noqa: F401  (fixtures)
from tests.references.test_instrument_catalog import ROOT, catalog_api, first  # noqa: F401


def set_due(client, item, due, status="Действует"):
    response = client.patch(ROOT + "/instruments/" + item["id"], json={
        "version": item["version"], "verified_at": "2025-01-01T00:00:00", "verification_due": due, "status": status})
    assert response.status_code == 200, response.text
    return response.json()["instrument"]


def measuring(client):
    return next(row for row in client.get(ROOT + "/instruments").json()["instruments"]
                if row["kind"] == "Средство измерений" and row["category"] == "СИ" and row["status"] == "Действует")


def test_list_status_follows_the_shop_date_inclusively(catalog_api):  # сегодня в тесте — 23.11.2026 по времени цеха
    item = measuring(catalog_api)
    for due, validity, shown in [("2026-11-22T00:00:00", "expired", "Просрочена"), ("2026-11-23T00:00:00", "soon", "До 30 дней"),
                                 ("2026-12-23T00:00:00", "soon", "До 30 дней"), ("2026-12-24T00:00:00", "valid", "Действует")]:
        item = set_due(catalog_api, item, due)
        assert (item["validity"], item["display_status"], item["status"]) == (validity, shown, "Действует")
        listed = next(row for row in catalog_api.get(ROOT + "/instruments").json()["instruments"] if row["id"] == item["id"])
        assert (listed["validity"], listed["display_status"]) == (validity, shown)


def test_stored_non_date_state_is_kept(catalog_api):
    item = set_due(catalog_api, measuring(catalog_api), "2026-11-01T00:00:00", status="Не используется")
    assert (item["validity"], item["display_status"]) == ("expired", "Не используется")


def test_exhausted_adapter_is_marked_in_the_list(catalog_api):
    client = catalog_api
    item = first(client)
    rf = client.put(f"/api/production/instruments/{item['id']}/rf-interfaces", json={
        "version": 0, "role": "adapter", "mating_resource": 500, "interfaces": [
            {"series": "SMA", "body": "вилка", "center": "штырь"}, {"series": "SMA", "body": "розетка", "center": "гнездо"}]})
    assert rf.status_code == 200, rf.text
    assert first(client)["mating_status"] is None
    for total, status in [(400, "warning"), (500, "exhausted")]:
        delta = total - (400 if total == 500 else 0)
        kind = "initial" if total == 400 else "manual"
        body = {"end": "A", "delta": delta, "kind": kind, "note": "журнал" if kind == "initial" else ""}
        assert client.post(f"/api/production/instruments/{item['id']}/matings", json=body).status_code == 200
        listed = next(row for row in client.get(ROOT + "/instruments").json()["instruments"] if row["id"] == item["id"])
        assert listed["mating_status"] == status


def test_client_due_with_a_zone_is_stored_as_the_shop_calendar_day(catalog_api):
    # Полночь цеха (Берлин), полночь прежнего пояса в UTC, дата без пояса — всё «до 09.12.2026»; ответ — просто дата.
    item = measuring(catalog_api)
    for sent in ("2026-12-09T00:00:00+01:00", "2026-12-08T21:00:00Z", "2026-12-08T23:00:00Z", "2026-12-09T15:45:00",
                 "2026-12-09"):
        item = set_due(catalog_api, item, sent)
        assert item["verification_due"] == "2026-12-09", sent


def test_list_query_count_does_not_grow_with_exhausted_adapters(catalog_api):
    client = catalog_api
    rows = client.get(ROOT + "/instruments").json()["instruments"][:3]
    queries = []
    listener = lambda *args: queries.append(args[2])  # noqa: E731
    event.listen(Engine, "before_cursor_execute", listener)
    try:
        counts = []
        for row in rows:
            rf = client.put(f"/api/production/instruments/{row['id']}/rf-interfaces", json={
                "version": 0, "role": "adapter", "mating_resource": 500, "interfaces": [
                    {"series": "SMA", "body": "вилка", "center": "штырь"}, {"series": "SMA", "body": "розетка", "center": "гнездо"}]})
            assert rf.status_code == 200, rf.text
            body = {"end": "A", "delta": 500, "kind": "manual", "note": ""}
            assert client.post(f"/api/production/instruments/{row['id']}/matings", json=body).status_code == 200
            queries.clear()
            listed = client.get(ROOT + "/instruments").json()["instruments"]
            counts.append(len(queries))
        assert sum(1 for entry in listed if entry["mating_status"] == "exhausted") == 3
    finally:
        event.remove(Engine, "before_cursor_execute", listener)
    assert counts[0] == counts[1] == counts[2], counts
