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
from app.shared.clock import shop_now
from app.shared.persistence import AuditEventRow, create_schema
from app.workflows import etk_refresh, techcard_holds
from tests.evidence_guards import evidence_unlocked

NOW = datetime(2026, 12, 21, 10, 0)
DOCUMENT = {"schema_version": 1, "operations": [{"code": "10", "connector": "A", "name": "Обработка A", "time": 10}]}


@pytest.fixture()
def env(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'cards.db'}", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[shop_now] = lambda: NOW
    yield TestClient(app), sessions
    app.dependency_overrides.pop(shop_now, None)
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

    real = techcard_holds.bulk_neighbour_holds

    def holds_then_a_build(session, current):
        result = real(session, current)
        built_after["answer"] = client.put(
            f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT})
        return result

    monkeypatch.setattr(techcard_holds, "bulk_neighbour_holds", holds_then_a_build)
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


def _fill(model, **given):
    """A row of `model` with every NOT NULL column without a default filled by type (the test names only the key columns)."""
    import datetime as dt
    import uuid
    from sqlalchemy import Boolean, Date, DateTime, Integer, JSON, Numeric, String, Text, Uuid

    values = dict(given)
    for column in model.__table__.columns:
        if column.name in values or column.nullable or column.default is not None or column.server_default is not None:
            continue
        kind = column.type
        values[column.name] = (
            uuid.uuid4() if isinstance(kind, Uuid) else 1 if isinstance(kind, Integer) else Decimal(1) if isinstance(kind, Numeric)
            else NOW if isinstance(kind, DateTime) else NOW.date() if isinstance(kind, Date) else True if isinstance(kind, Boolean)
            else {} if isinstance(kind, JSON) else "x" if isinstance(kind, (String, Text)) else None)
    return model(**values)


@pytest.mark.parametrize("which", ["task", "plan", "goods"])
def test_holders_are_found_by_the_text_key_in_any_spelling(env, which):
    from app.modules.production.infrastructure import ProductionPlanEventRow, ProductionTaskRow
    from app.modules.shipping.infrastructure import FinishedGoodRow

    client, sessions = env
    card = _create(client)
    model, keys = {
        "task": (ProductionTaskRow, dict(project="621к.2", item="кб 1")),
        "plan": (ProductionPlanEventRow, dict(project="621К.2", item_index="КБ-1", kind="Комментарий", blocker="")),
        "goods": (FinishedGoodRow, dict(project="621К.2", item_index="КБ1")),
    }[which]
    with sessions() as session:
        row = _fill(model, **keys)
        session.add(row)
        session.commit()
        row_id = row.id
    refused = _delete(client, card)
    assert refused.status_code == 422 and "КБ1" in refused.json()["detail"]
    with sessions() as session:
        with evidence_unlocked(session, model.__tablename__):
            session.delete(session.get(model, row_id))
        session.commit()
    assert _delete(client, card).status_code == 200


def _user(session, name="Иванов И."):
    from app.modules.identity.infrastructure import IdentityUserRow

    user = _fill(IdentityUserRow, name=name, login=f"u{uuid4().hex[:8]}", email=f"{uuid4().hex[:8]}@example.test")
    session.add(user)
    session.flush()
    return user


def test_a_fresh_draft_holds_the_card_by_name_and_an_old_one_goes_with_it_and_is_listed(env):
    from datetime import timedelta
    from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
    from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow

    client, sessions = env
    card = _create(client)
    with sessions() as session:
        user = _user(session)
        session.add(_fill(GeneratorDraftRow, user_id=user.id, project="621К.2", item_index="КБ1", payload={},
                          updated_at=NOW - timedelta(hours=3)))
        session.add(_fill(AssemblyDraftRow, project="621К.2", item_index="КБ1", status="draft", author="Петров П.",
                          drawing_document_id=None, updated_at=NOW - timedelta(days=2)))
        session.commit()
    refused = _delete(client, card)
    # 07:00 без пояса читается как UTC (as_utc) — 08:00 по времени цеха (Берлин, зима)
    assert refused.status_code == 422 and "черновик генератора: Иванов И., 21.12 08:00" in refused.json()["detail"]
    assert "Петров" not in refused.json()["detail"]
    preview = client.get(f"/api/techcards/projects/{card['id']}/delete-preview").json()
    assert preview["holds"] == ["черновик генератора: Иванов И., 21.12 08:00"] or any("Иванов" in item for item in preview["holds"])
    assert preview["drafts"] == ["черновик сборки: Петров П., 19.12 11:00"]
    with sessions() as session:
        for row in session.scalars(select(GeneratorDraftRow)):
            row.updated_at = NOW - timedelta(days=3)
        session.commit()
    preview = client.get(f"/api/techcards/projects/{card['id']}/delete-preview").json()
    assert preview["holds"] == [] and len(preview["drafts"]) == 2
    assert _delete(client, card).status_code == 200
    with sessions() as session:
        assert session.scalars(select(AssemblyDraftRow)).first() is None
        assert session.scalars(select(GeneratorDraftRow)).first() is None
        event_row = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "techcards.project_card_deleted")).one()
    assert event_row.details["черновики сборки"] == "1" and "Иванов И." in event_row.details["ушли черновики"]
    assert "manual_operation_keys" in event_row.details["было"]


def test_a_final_assembly_result_holds_the_card(env):
    from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow

    client, sessions = env
    card = _create(client)
    with sessions() as session:
        session.add(_fill(AssemblyDraftRow, project="621К.2", item_index="КБ1", status="final", drawing_document_id=None))
        session.commit()
    refused = _delete(client, card)
    assert refused.status_code == 422 and "итог сборки" in refused.json()["detail"]


def test_the_preview_lists_what_is_lost_with_a_card_without_a_document(env):
    client, _ = env
    card = client.post("/api/techcards/projects", json={
        "project": "621К.2", "item_index": "КБ1", "product_name": "Жгут", "source_calculation": "", "deadline": "2027-01-15",
    }).json()
    preview = client.get(f"/api/techcards/projects/{card['id']}/delete-preview").json()
    assert preview == {"holds": [], "steps": [], "lost": ["срок 15.01.2027"], "drafts": []}


def test_holders_are_cut_by_project_in_sql_not_loaded_whole(env, monkeypatch):
    from app.modules.production.infrastructure import ProductionTaskRow

    client, sessions = env
    card = _create(client)
    with sessions() as session:
        for number in range(30):
            session.add(_fill(ProductionTaskRow, project=f"{700 + number}К.1", item="КБ1", source_idempotency_key=f"k{number}", number=f"N{number}"))
        session.commit()
    calls = []
    real = techcard_holds.normalize_project_number
    monkeypatch.setattr(techcard_holds, "normalize_project_number", lambda value: calls.append(value) or real(value))
    assert _delete(client, card).status_code == 200
    assert not [value for value in calls if str(value).startswith("7")], "foreign projects' rows must not reach Python"


def test_the_list_carries_short_holds_for_a_whole_page_in_a_fixed_number_of_statements(env):
    from sqlalchemy import event as sa_event

    client, sessions = env
    reserve = dict(version=1, article="A", warehouse="ЦАР", grn="G", package="", unit="шт", quantity=Decimal("1"),
                   consumed=Decimal("0"), consumed_by="", created_at=NOW, created_by="t")

    def statements() -> int:
        count = []
        engine = sessions.kw["bind"]
        listener = lambda *args: count.append(1)  # noqa: E731
        sa_event.listen(engine, "before_cursor_execute", listener)
        try:
            assert client.get("/api/techcards/projects").status_code == 200
        finally:
            sa_event.remove(engine, "before_cursor_execute", listener)
        return len(count)

    first = _create(client, project="700К.1", index="КБ1")
    with sessions() as session:
        session.add(FulfillmentKitReserveRow(id=uuid4(), project="700К.1", item_index="КБ1", lot_id=uuid4(), **reserve))
        session.commit()
    one = statements()
    for number in range(2, 12):
        _create(client, project=f"70{number}К.1", index="КБ1")
    assert statements() == one, "one bounded call for the page, not a query per card"
    items = {item["project"]: item for item in client.get("/api/techcards/projects").json()["items"]}
    assert items["700К.1"]["delete_holds"] == ["резерв"] and items["702К.1"]["delete_holds"] == []
    built = client.put(f"/api/techcards/projects/{first['id']}/etk", json={"version": first["version"], "document": DOCUMENT}).json()
    assert "delete_holds" not in {item["id"]: item for item in client.get("/api/techcards/projects").json()["items"]}[built["id"]]
