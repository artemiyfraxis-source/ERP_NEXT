"""Запись журнала плана: двойной щелчок и две записи сразу (PP-01) — одна запись, повтор номера или 409 по-русски."""

from __future__ import annotations

from app.main import app
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from tests.production.test_api import MASTER_ID, _as, _put_registry, production_api  # noqa: F401  (fixture)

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


def test_repeat_check_compares_instants_not_wall_clocks_and_authors_by_id():
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    from app.modules.production.plan import PLAN_KINDS, PlanEvent
    from app.modules.production.plan_application import _is_repeat

    moscow = datetime(2026, 12, 18, 12, 0, 0, tzinfo=ZoneInfo("Europe/Moscow"))
    kind = PLAN_KINDS["note"]
    stored = PlanEvent("708К.2", moscow.astimezone(timezone.utc), "Мастер", kind, text="Тот же")  # as PostgreSQL returns it
    again = PlanEvent("708К.2", moscow + timedelta(seconds=2), "Мастер", kind, text="Тот же")
    author = uuid4()

    assert _is_repeat(stored, again, author, author)
    assert not _is_repeat(stored, again, uuid4(), author)  # another user with the same display name
    assert not _is_repeat(stored, PlanEvent("708К.2", moscow, "Мастер", kind, text="Другой"), author, author)
    assert not _is_repeat(stored, PlanEvent("708К.2", moscow + timedelta(seconds=30), "Мастер", kind, text="Тот же"), author, author)


def test_second_identical_status_change_returns_the_first_not_a_conflict(production_api):
    client, _ = production_api
    _register(client)
    _as(MASTER_ID, "Руководитель проектов", {"pm"}, {"projects": "edit", "production": "edit"})
    cancel = {"project": "708К.2", "kind": "status", "value": "Отменён", "text": "Заказчик отказался"}
    first = client.post("/api/production/plan/events", json=cancel)
    second = client.post("/api/production/plan/events", json=cancel)

    assert (first.status_code, second.status_code) == (201, 201), second.text
    assert first.json()["event"]["id"] == second.json()["event"]["id"]


def test_a_different_comment_is_not_swallowed(production_api):
    client, _ = production_api
    _register(client)
    one = client.post("/api/production/plan/events", json={"project": "708К.2", "kind": "note", "text": "Раз"})
    two = client.post("/api/production/plan/events", json={"project": "708К.2", "kind": "note", "text": "Два"})
    assert one.json()["event"]["id"] != two.json()["event"]["id"]


def test_only_the_sequence_index_counts_as_a_lost_race():
    from sqlalchemy.exc import IntegrityError

    from app.modules.production.plan_api import _is_sequence_conflict

    race = IntegrityError("x", {}, Exception("UNIQUE constraint failed: production_plan_events.project, production_plan_events.sequence"))
    check = IntegrityError("x", {}, Exception("CHECK constraint failed: ck_production_plan_events_kind"))
    fk = IntegrityError("x", {}, Exception("FOREIGN KEY constraint failed"))
    assert _is_sequence_conflict(race)
    assert not _is_sequence_conflict(check) and not _is_sequence_conflict(fk)
