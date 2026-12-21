"""«Удалить карточку ТК»: удаляется только карточка, на которую ничего не опирается; проверка и удаление — одна транзакция."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.main import app
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow
from app.modules.techcards.infrastructure import ProjectTechcardRow, SqlAlchemyTechcardsUnitOfWork, TechcardRevisionRow
from app.shared.clock import moscow_now
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import etk_refresh, techcard_holds

NOW = datetime(2026, 12, 21, 10, 0)
DOCUMENT = {"schema_version": 1, "operations": [{"code": "10", "connector": "A", "name": "Обработка A", "time": 10}]}


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'cards.db'}", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app), sessions
    app.dependency_overrides.pop(moscow_now, None)
    del app.state.techcards_uow_factory
    engine.dispose()


def _create(client, project="621К.2", index="КБ1"):
    return client.post("/api/techcards/projects", json={
        "project": project, "item_index": index, "product_name": "Жгут", "source_calculation": "",
    }).json()


def _delete(client, card):
    return client.request("DELETE", f"/api/techcards/projects/{card['id']}", json={"version": card["version"]})


def _ids(client):
    return {item["id"] for item in client.get("/api/techcards/projects").json()["items"]}


def test_a_never_built_card_is_deleted_and_journaled(env):
    client, sessions = env
    card = _create(client)
    answer = _delete(client, card)
    assert answer.status_code == 200
    assert card["id"] not in _ids(client)
    with sessions() as session:
        event_row = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "techcards.project_card_deleted")).one()
    assert event_row.details["project"] == "621К.2" and "Жгут" in event_row.details["было"]


def test_a_card_with_a_built_etk_is_refused_until_the_draft_is_removed(env):
    client, _ = env
    card = _create(client)
    built = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT}).json()
    refused = _delete(client, built)
    assert refused.status_code == 422 and "собранная ЭТК" in refused.json()["detail"]
    discarded = client.request("DELETE", f"/api/techcards/projects/{card['id']}/etk", json={"version": built["version"]}).json()
    assert _delete(client, discarded).status_code == 200


def test_an_issued_card_is_refused_and_stays(env):
    client, _ = env
    card = _create(client)
    built = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT}).json()
    issued = client.post(f"/api/techcards/projects/{card['id']}/issue", json={"version": built["version"]}).json()
    refused = _delete(client, issued)
    assert refused.status_code == 422 and "выдавалась" in refused.json()["detail"]
    assert card["id"] in _ids(client)


def test_a_card_with_a_revision_row_is_refused(env):
    client, sessions = env
    card = _create(client)
    with sessions() as session:
        session.add(TechcardRevisionRow(id=uuid4(), project_card_id=__import__("uuid").UUID(card["id"]), revision=1, reason="x", 
                                        actor_name="a", occurred_at=NOW, document={}, source="manual", diff=None))
        session.commit()
    refused = _delete(client, card)
    assert refused.status_code == 422 and "ревизии" in refused.json()["detail"]


def test_a_kit_reserve_of_the_same_kb_holds_the_card_but_a_released_one_does_not(env):
    client, sessions = env
    card = _create(client)
    reserve = dict(id=uuid4(), version=1, project="621К.2", item_index="КБ1", article="A", lot_id=uuid4(), warehouse="ЦАР",
                   grn="G", package="", unit="шт", quantity=Decimal("1"), consumed=Decimal("0"), consumed_by="",
                   created_at=NOW, created_by="t")
    with sessions() as session:
        session.add(FulfillmentKitReserveRow(**reserve))
        session.commit()
    refused = _delete(client, card)
    assert refused.status_code == 422 and "резерв" in refused.json()["detail"] and "КБ1" in refused.json()["detail"]
    with sessions() as session:
        session.get(FulfillmentKitReserveRow, reserve["id"]).released_at = NOW
        session.commit()
    assert _delete(client, card).status_code == 200


def test_a_stale_version_is_refused_and_the_card_stays(env):
    client, _ = env
    card = _create(client)
    answer = client.request("DELETE", f"/api/techcards/projects/{card['id']}", json={"version": card["version"] + 5})
    assert answer.status_code == 422
    assert card["id"] in _ids(client)


def test_a_missing_card_is_404(env):
    client, _ = env
    answer = client.request("DELETE", f"/api/techcards/projects/{uuid4()}", json={"version": 1})
    assert answer.status_code == 404


def test_two_writers_a_build_that_saves_between_check_and_delete_wins_and_nothing_is_orphaned(env, monkeypatch):
    """The delete passed its checks; a build commits before the DELETE: the row version stops the delete (409)."""
    client, sessions = env
    card = _create(client)
    built_after = {}

    real = techcard_holds.neighbour_holds

    def holds_then_a_build(session, current):
        result = real(session, current)
        built_after["answer"] = client.put(
            f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT})
        return result

    monkeypatch.setattr(techcard_holds, "neighbour_holds", holds_then_a_build)
    answer = _delete(client, card)
    assert built_after["answer"].status_code == 200
    assert answer.status_code == 409
    with sessions() as session:
        row = session.get(ProjectTechcardRow, __import__("uuid").UUID(card["id"]))
        assert row is not None and row.document is not None


def test_two_writers_a_delete_that_commits_first_makes_the_build_fail_without_a_resurrected_row(env):
    client, sessions = env
    card = _create(client)
    assert _delete(client, card).status_code == 200
    late = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT})
    assert late.status_code == 404
    assert card["id"] not in _ids(client)
    with sessions() as session:
        assert session.scalars(select(ProjectTechcardRow)).first() is None


def test_the_automatic_refresh_survives_a_card_deleted_while_its_request_is_pending(env):
    client, sessions = env
    card = _create(client)
    assert _delete(client, card).status_code == 200
    ctx = None  # a deleted card is answered before the context is touched
    result = etk_refresh._refresh_one(sessions, __import__("uuid").UUID(card["id"]), ctx, False)
    assert result.status == "unchanged"


def test_a_build_that_read_the_card_before_the_delete_cannot_bring_it_back(env):
    from dataclasses import replace
    from sqlalchemy.orm.exc import StaleDataError

    client, sessions = env
    card = _create(client)
    with SqlAlchemyTechcardsUnitOfWork(sessions) as reader:
        stale = reader.techcards.get(__import__("uuid").UUID(card["id"]))
        assert _delete(client, card).status_code == 200
        with pytest.raises(StaleDataError):
            reader.techcards.save(replace(stale, version=stale.version + 1, document=DOCUMENT))
            reader.commit()
    with sessions() as session:
        assert session.scalars(select(ProjectTechcardRow)).first() is None
