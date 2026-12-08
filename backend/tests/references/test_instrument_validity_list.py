"""Список «Средства измерений»: статус выводится сервером из даты (московской, включительно), исчерпанный ресурс виден в списке."""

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


def test_list_status_follows_the_moscow_date_inclusively(catalog_api):  # сегодня в тесте — 23.11.2026 по Москве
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
