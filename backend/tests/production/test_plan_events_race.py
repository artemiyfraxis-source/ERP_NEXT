"""Запись журнала плана: двойной щелчок и две записи сразу (PP-01) — одна запись, повтор номера или 409 по-русски."""

from __future__ import annotations

from app.main import app
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from tests.production.test_api import _put_registry, production_api  # noqa: F401  (fixture)

CONFLICT = "Запись уже изменили — обновите лист"


def _register(client):
    saved = _put_registry(client, json={"projects": [{
        "project": "708К.2", "customer": "Заказчик", "opened_on": "2026-09-01",
        "status": "Новый", "terminal": False,
    }]})
    assert saved.status_code == 200, saved.text
    assert client.post("/api/production/plan/events", json={
        "project": "708К.2", "kind": "note", "text": "Первая",
    }).status_code == 201


def _journal(client):
    rows = client.get("/api/production/plan").json()["rows"]
    return next(row for row in rows if row["project"] == "708К.2")["events"]


def test_repeated_deadline_within_seconds_writes_one_event(production_api):
    client, _ = production_api
    _register(client)
    payload = {"project": "708К.2", "kind": "deadline", "deadline": "2027-03-01"}
    responses = [client.post("/api/production/plan/events", json=payload) for _ in range(3)]

    assert [item.status_code for item in responses] == [201, 201, 201]
    assert len({item.json()["event"]["id"] for item in responses}) == 1
    assert [event["kind"] for event in _journal(client)].count("Дедлайн") == 1


def test_repeated_mark_is_one_event_but_a_different_value_is_a_new_one(production_api):
    client, _ = production_api
    _register(client)
    flag = {"project": "708К.2", "kind": "mark", "field": "kit_checked", "value": "да"}
    first = client.post("/api/production/plan/events", json=flag)
    second = client.post("/api/production/plan/events", json=flag)
    third = client.post("/api/production/plan/events", json={**flag, "value": "нет"})

    assert first.json()["event"]["id"] == second.json()["event"]["id"] != third.json()["event"]["id"]


def test_losing_a_sequence_race_retries_with_the_next_number(production_api, monkeypatch):
    client, _ = production_api
    _register(client)
    real = SqlAlchemyPlanEventRepository.last_sequence
    calls = []

    def last_sequence(self, project):
        calls.append(project)
        # The first attempt sees the journal as it was before the other writer.
        return 0 if len(calls) == 1 else real(self, project)

    monkeypatch.setattr(SqlAlchemyPlanEventRepository, "last_sequence", last_sequence)
    response = client.post("/api/production/plan/events", json={"project": "708К.2", "kind": "note", "text": "Вторая"})

    assert response.status_code == 201, response.text
    with app.state.production_uow_factory() as uow:
        sequences = sorted(event.sequence for event in uow.plan_events.list(project="708К.2"))
    assert sequences == [1, 2]


def test_a_persistent_conflict_answers_409_in_russian_without_the_database_text(production_api, monkeypatch):
    client, _ = production_api
    _register(client)
    monkeypatch.setattr(SqlAlchemyPlanEventRepository, "last_sequence", lambda self, project: 0)
    response = client.post("/api/production/plan/events", json={"project": "708К.2", "kind": "note", "text": "Третья"})

    assert response.status_code == 409
    assert response.json()["detail"] == CONFLICT
    assert "IntegrityError" not in response.text and "UNIQUE" not in response.text
