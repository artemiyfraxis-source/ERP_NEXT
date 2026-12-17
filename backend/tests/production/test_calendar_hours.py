"""«Календарь цеха»: чистое время не больше смены без перерывов (проход 17.12, PROD-22)."""

from datetime import time

from app.modules.production.api import shift_net_seconds
from tests.production.test_api import production_api  # noqa: F401 — фикстура


def _put(client, hours, breaks=(("13:00", "14:00"),), start="09:00", finish="18:00"):
    return client.put("/api/production/calendar", json={
        "holidays": [], "absences": [],
        "shift": {"weekdays": [0, 1, 2, 3, 4], "start": start, "finish": finish, "breaks": [list(item) for item in breaks],
                  "effective_hours": hours},
    })


def test_net_time_of_a_shift_subtracts_merged_breaks():
    nine, eighteen = time(9), time(18)
    assert shift_net_seconds(nine, eighteen, [(time(13), time(14))]) == 8 * 3600
    # Пересекающиеся перерывы не вычитаются дважды; выходящий за смену обрезается.
    assert shift_net_seconds(nine, eighteen, [(time(13), time(14)), (time(13, 30), time(14, 30))]) == int(7.5 * 3600)
    assert shift_net_seconds(nine, eighteen, [(time(17), time(19))]) == 8 * 3600


def test_net_time_above_the_shift_is_refused_with_the_limit(production_api):  # noqa: F811
    client, _ = production_api
    before = client.get("/api/production/calendar").json()

    refused = _put(client, "9")

    assert refused.status_code == 422
    assert refused.json()["detail"] == "Чистое время не может быть больше смены без перерывов (8 ч)"
    assert client.get("/api/production/calendar").json() == before


def test_limit_is_named_with_a_fraction(production_api):  # noqa: F811
    client, _ = production_api
    refused = _put(client, "8", breaks=(("13:00", "13:30"), ("16:00", "16:30")), start="09:00", finish="17:30")
    assert refused.status_code == 422
    assert refused.json()["detail"].endswith("(7,5 ч)")


def test_net_time_equal_to_the_shift_is_saved(production_api):  # noqa: F811
    client, _ = production_api
    assert _put(client, "8").status_code == 204
    assert client.get("/api/production/calendar").json()["shift"]["effective_hours"] == "8"
    assert _put(client, "7.25").status_code == 204
