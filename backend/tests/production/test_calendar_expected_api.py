"""«Календарь цеха»: запись сверяется с тем, что окно видело при открытии — правки другого компьютера не затираются."""

from tests.production.test_api import production_api  # noqa: F401 — фикстура


def _shown(client):
    shown = client.get("/api/production/calendar").json()
    return {
        "holidays": shown["holidays"],
        "absences": [
            {key: item[key] for key in ("operator_id", "from_date", "to_date", "kind")}
            for item in shown["absences"] if not item["leave_request_id"]
        ],
        "shift": shown["shift"],
    }


def _save(client, operator_id, holidays, expected):
    return client.put("/api/production/calendar", json={
        "holidays": holidays,
        "absences": [{"operator_id": str(operator_id), "from_date": "2026-12-15", "to_date": "2026-12-16", "kind": "Больничный"}],
        "shift": {"weekdays": [0, 1, 2, 3, 4], "start": "09:00", "finish": "17:30", "breaks": [["13:00", "13:30"]], "effective_hours": "8.3"},
        "expected": expected,
    })


def test_saves_when_the_calendar_is_what_the_window_saw(production_api):
    client, operator_id = production_api
    expected = _shown(client)

    saved = _save(client, operator_id, ["2026-12-31"], expected)

    assert saved.status_code == 204, saved.text
    after = client.get("/api/production/calendar").json()
    assert after["holidays"] == ["2026-12-31"]
    assert after["shift"]["effective_hours"] == "8.3"
    assert [(item["from_date"], item["kind"]) for item in after["absences"]] == [("2026-12-15", "Больничный")]
    # Только что записанное и есть «что видит окно»: следующая запись с ним проходит.
    assert _save(client, operator_id, ["2026-12-31", "2027-01-02"], _shown(client)).status_code == 204


def test_refuses_and_writes_nothing_when_another_computer_changed_it(production_api):
    client, operator_id = production_api
    expected = _shown(client)
    # Другой компьютер успел добавить праздник.
    assert client.put("/api/production/calendar", json={"holidays": ["2026-11-04"], "absences": []}).status_code == 204
    before = client.get("/api/production/calendar").json()

    refused = _save(client, operator_id, ["2026-12-31"], expected)

    assert refused.status_code == 409, refused.text
    assert "другом компьютере" in refused.json()["detail"]
    assert client.get("/api/production/calendar").json() == before


def test_a_changed_shift_is_a_change_too(production_api):
    client, operator_id = production_api
    expected = _shown(client)
    other = dict(expected, shift=dict(expected["shift"], effective_hours="6.5"))

    assert _save(client, operator_id, [], other).status_code == 409
