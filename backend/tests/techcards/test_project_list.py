"""«Техкарты проектов»: the list answers summaries (production, 173 cards, did not answer in 20 s while every item
carried its whole enriched ETK); the card's own GET gives the document."""

from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.techcards.etk_builder import build_etk
from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.operation_cards import parse_operation_library
from app.shared.clock import shop_now
from app.shared.persistence import create_schema

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = json.loads((ROOT / "data" / "techcard-library.json").read_text(encoding="utf-8"))
FIXTURES = json.loads((Path(__file__).parent / "fixtures" / "current-etk.json").read_text(encoding="utf-8"))
CARDS = parse_operation_library(LIBRARY["templates"])
NOW = datetime(2026, 12, 10, 10, 0)
# 720К.-КБ1: 1 cutWire · 2 prsTerm · 3 insTerm · 4 prsTerm · 5 insTerm.
GROUPS = {
    "blocks": [{"key": "cut", "ops": [1]}, {"key": "A", "ops": [3, 2]}, {"key": "B", "ops": [5, 4], "final": True}],
    "edges": [{"from": "cut", "to": "A", "per_unit": 2}, {"from": "A", "to": "B"}],
}
SUMMARY_KEYS = {
    "id", "version", "project", "item_index", "product_name", "deadline", "status", "revision", "has_document",
    "operations", "pf_pending", "review_note", "updated_at", "issued_at", "issued_local",
}


@pytest.fixture()
def world():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_schema(engine)
    statements: list[str] = []
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[shop_now] = lambda: NOW
    yield TestClient(app), statements
    app.dependency_overrides.pop(shop_now, None)
    del app.state.techcards_uow_factory
    engine.dispose()


def _card(client: TestClient, item_index: str, *, document: dict | None = None, issue: bool = False) -> dict:
    card = client.post("/api/techcards/projects", json={
        "project": "720К.", "item_index": item_index, "product_name": "Жгут", "source_calculation": "",
    }).json()
    if document is not None:
        card = client.put(f"/api/techcards/projects/{card['id']}/etk", json={"version": card["version"], "document": document}).json()
    if issue:
        card = client.post(f"/api/techcards/projects/{card['id']}/issue", json={"version": card["version"]}).json()
    return card


def _document() -> dict:
    return build_etk(deepcopy(FIXTURES["files"]["kit-720К.-КБ1.json"]["payload"]["config"]), CARDS)


def _pf_pending_of_the_card(client: TestClient, card_id: str) -> bool:
    """The screen's `pfPending` over the card as its own GET returns it: a scheme with blocks, derived."""
    route = (client.get(f"/api/techcards/projects/{card_id}").json()["document"] or {}).get("route")
    return bool(route and route["blocks"]) and route["source"] not in ("manual", "generated")


def test_the_list_answers_summaries_and_the_card_its_document(world):
    client, _ = world
    empty = _card(client, "КБ1")
    derived = _card(client, "КБ2", document=_document(), issue=True)
    manual = _card(client, "КБ3", document=_document(), issue=True)
    saved = client.put(f"/api/techcards/projects/{manual['id']}/route", json={"version": manual["version"], "route": GROUPS})
    assert saved.status_code == 200, saved.text

    items = {item["id"]: item for item in client.get("/api/techcards/projects").json()["items"]}

    # a never-built card also says what keeps it from being deleted (empty list = may be deleted); built cards do not
    assert all(set(item) == SUMMARY_KEYS | ({"delete_holds"} if item["id"] == empty["id"] else set()) for item in items.values())
    assert items[empty["id"]].pop("delete_holds") == []
    assert items[empty["id"]] | {"updated_at": "", "id": ""} == {
        "id": "", "version": 1, "project": "720К.", "item_index": "КБ1", "product_name": "Жгут", "deadline": None,
        "status": "Черновик", "revision": 0, "has_document": False, "operations": 0, "pf_pending": False,
        "review_note": None, "updated_at": "", "issued_at": None, "issued_local": None,
    }
    assert items[derived["id"]]["status"] == "Выдана" and items[derived["id"]]["operations"] == 5
    # «ПФ не настроены» is the rule the screen applies to the card's own document
    for card, pending in ((empty, False), (derived, True), (manual, False)):
        assert items[card["id"]]["pf_pending"] is pending
        if card is not empty:
            assert _pf_pending_of_the_card(client, card["id"]) is pending
    assert client.get(f"/api/techcards/projects/{derived['id']}").json()["document"]["operations"]


def test_the_list_reads_the_cards_in_one_statement_whatever_their_number(world):
    client, statements = world
    for index in range(1, 7):
        _card(client, f"КБ{index}", document=_document(), issue=index % 2 == 0)

    statements.clear()
    response = client.get("/api/techcards/projects")

    assert response.status_code == 200 and len(response.json()["items"]) == 6
    reads = [sql for sql in statements if sql.lstrip().upper().startswith("SELECT")]
    # one read of the cards: no kitsets, issued lots, template library or references per card
    assert len(reads) == 1, reads
    assert "FROM techcard_projects" in reads[0]
    assert len(response.content) < 6 * 1024
