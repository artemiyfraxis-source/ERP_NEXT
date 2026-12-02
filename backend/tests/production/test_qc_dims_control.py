"""«Размеры» в ОТК: средство контроля без поверки (линейка, рулетка) годится, остальным измерениям нужна поверка."""

from tests.production.test_api import production_api  # noqa: F401
from tests.workflows.test_coax_vswr_api import _as
from tests.production.test_qc_items import QUALITY, _board, _card, _coax_task, _hand, _items
from tests.workflows.test_coax_vswr_api import GOOD, _body, _instrument


def _control(client, number="СИ-010", **extra):
    response = client.post("/api/production/instruments", json={
        "inventory_number": number, "name": "Рулетка", "instrument_type": "Рулетка",
        "kind": "Средство контроля", "status": "Действует", **extra})
    assert response.status_code == 200, response.text
    return response.json()["instrument"]


def _dims(client, serial_id, instrument_id):
    card = _card(client, serial_id)
    check = next(item for item in card["checks"] if item["kind"] == "dimensions")
    return client.post(f"/api/production/qc/items/{serial_id}/checks/{check['position']}", json={
        "version": card["item"]["version"], "result": "ok", "instrument_id": instrument_id}), card


def test_dimensions_accept_a_control_tool_without_verification(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-dims-1", quantity=1)
    _hand(task, 1)
    serial = _items(_board(client), "waiting")[0]["serial_id"]
    ruler = _control(client)
    assert ruler["verification_due"] is None
    response, card = _dims(client, serial, ruler["id"])
    assert response.status_code == 200, response.text
    assert any(entry["id"] == ruler["id"] and entry["without_verification"] for entry in card["instruments"])
    saved = next(item for item in _card(client, serial)["checks"] if item["kind"] == "dimensions")
    assert saved["result"] == "ok" and saved["instrument_id"] == ruler["id"]


def test_a_control_tool_is_refused_for_vswr(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-dims-2", quantity=1)
    _hand(task, 1)
    ruler = _control(client)
    response = client.post("/api/production/vswr", json=_body(task, ruler, GOOD, position=1))
    assert response.status_code == 422, response.text
    assert "только для проверки" in response.json()["detail"]


def test_an_unverified_ordinary_instrument_is_still_refused_for_dimensions(production_api):  # noqa: F811
    client, _ = production_api
    task = _coax_task(client, "qc-dims-3", quantity=1)
    _hand(task, 1)
    serial = _items(_board(client), "waiting")[0]["serial_id"]
    created = client.post("/api/production/instruments", json={
        "inventory_number": "СИ-011", "name": "Штангенциркуль", "instrument_type": "Штангенциркуль",
        "status": "Поверка не подтверждена"})
    assert created.status_code == 200, created.text
    response, _card_ = _dims(client, serial, created.json()["instrument"]["id"])
    assert response.status_code == 422 and "Поверка" in response.json()["detail"]


def test_a_control_tool_cannot_carry_verification(production_api):  # noqa: F811
    client, _ = production_api
    _as(QUALITY)
    response = client.post("/api/production/instruments", json={
        "inventory_number": "СИ-012", "name": "Линейка", "instrument_type": "Линейка", "kind": "Средство контроля",
        "status": "Действует", "verification_number": "ПВ-1", "verified_at": "2026-09-01T00:00:00",
        "verification_due": "2027-09-01T00:00:00"})
    assert response.status_code == 422, response.text
