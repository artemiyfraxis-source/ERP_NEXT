"""«Производство» → «Реестр изделий»: все изделия заданий с заводским номером, замером КСВН, решением ОТК и паспортом."""

from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_passport_pdf import _measured, configured  # noqa: F401
from tests.workflows.test_coax_vswr_api import _as


def test_registry_lists_every_item_with_measurement_passport_and_status(production_api):  # noqa: F811
    client, _ = production_api
    task, passport, _pdf, _instrument = _measured(client)
    factory = passport["product"]["factory_number"]
    _as({"quality": "view"})   # ОТК на просмотр читает реестр

    listed = client.get("/api/production/registry")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 3 and len(body["rows"]) == 3
    assert body["counts"]["Принято ОТК"] == 1 and body["counts"]["В работе"] == 2
    project = body["rows"][0]["project"]
    assert body["projects"] == [project]
    first = next(row for row in body["rows"] if row["factory_number"] == factory)
    assert first["status"] == "Принято ОТК" and first["item"] == "КБ1" and first["position"] == 1
    assert first["task_number"] == task["number"] and first["date"] == "2026-09-22"
    assert first["vswr"]["verdict"] == "pass" and first["vswr"]["verdict_name"] == "Годно"
    assert first["vswr"]["max_vswr"] == 1.3 and first["vswr"]["max_vswr_mhz"] == 2400 and first["vswr"]["norm"] is not None
    assert first["passport"]["version"] == 1
    assert first["passport"]["pdf_url"] == f"/api/production/vswr/tasks/{task['id']}/serials/1/passport.pdf"
    assert first["passport"]["public_url"] == passport["public_url"]
    others = [row for row in body["rows"] if row["serial_id"] != first["serial_id"]]
    assert all(row["vswr"] is None and row["passport"] is None and row["qc"] is None for row in others)
    assert client.get(first["passport"]["pdf_url"]).status_code == 200


def test_registry_filters_search_and_pages(production_api):  # noqa: F811
    client, _ = production_api
    _task, passport, _pdf, _instrument = _measured(client)
    factory = passport["product"]["factory_number"]
    _as({"production": "view"})

    def rows(**params):
        response = client.get("/api/production/registry", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    accepted = rows(status="Принято ОТК")
    assert accepted["total"] == 1 and accepted["rows"][0]["factory_number"] == factory
    assert accepted["counts"]["В работе"] == 2   # счётчики — без фильтра статуса
    assert rows(q=factory.lower())["total"] == 1
    assert rows(q="кб1 " + factory.rsplit(".", 1)[0])["total"] >= 1
    assert rows(q="нет-такого")["total"] == 0
    assert rows(project=accepted["rows"][0]["project"])["total"] == 3
    assert rows(project="000")["total"] == 0
    assert rows(date_from="2030-01-01")["total"] == 0
    assert rows(date_from="2026-09-22", date_to="2026-09-22", status="Принято ОТК")["total"] == 1
    page = rows(limit=2, offset=2)
    assert page["total"] == 3 and len(page["rows"]) == 1
    assert client.get("/api/production/registry", params={"status": "Неизвестно"}).status_code == 422


def test_registry_is_closed_without_production_or_quality(production_api):  # noqa: F811
    client, _ = production_api
    _as({"warehouse": "view"})
    assert client.get("/api/production/registry").status_code == 403
