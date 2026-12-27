"""«Удалить проект…»: проект с выданной ЭТК или выпуском ТД не удаляет никто, черновики уходят как раньше; ревизии ЭТК и
выпуски ТД не удаляет ни один путь приложения (их хранят 5 лет, владелец 26.10.2026)."""

import base64
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentUnitOfWork
from app.modules.identity.domain import ADMIN_MODE_LEVEL, LEVEL_SEED
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.modules.shipping.infrastructure import SqlAlchemyShippingUnitOfWork
from app.modules.techcards.card_holds import project_holds, project_refusal
from app.modules.techcards.infrastructure import (
    ProjectTechcardRow, SqlAlchemyTechcardRepository, SqlAlchemyTechcardsUnitOfWork, TechcardRevisionRow,
)
from app.modules.techcards.project_cards import operation_key
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.modules.warehouse.infrastructure import SqlAlchemyWarehouseUnitOfWork
from app.shared.clock import shop_now, shop_today
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow, Base, create_schema
from tests.factories import Actor
from tests.techcards.calc_sheets import FakeSheets, calc_sheets

NOW = datetime(2026, 12, 22, 10, 0)
PROJECT = "708К.4"
URL = f"/api/techcards/kitsets/{PROJECT}"
CARDS = "/api/techcards/projects"
CALC = "https://docs.google.com/spreadsheets/d/1AbC-calc_id/edit#gid=0"
DOCUMENT = {"schema_version": 1, "operations": [{"code": "10", "connector": "A", "name": "Обработка A", "time": 10}]}
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
FACTORIES = {
    "techcards_uow_factory": SqlAlchemyTechcardsUnitOfWork, "production_uow_factory": SqlAlchemyProductionUnitOfWork,
    "fulfillment_uow_factory": SqlAlchemyFulfillmentUnitOfWork, "shipping_uow_factory": SqlAlchemyShippingUnitOfWork,
    "uow_factory": SqlAlchemyUnitOfWork, "procurement_uow_factory": SqlAlchemyProcurementUnitOfWork,
    "warehouse_uow_factory": SqlAlchemyWarehouseUnitOfWork,
}


class Env:
    """The API over a database with the foreign keys on (as PostgreSQL has them) and a project from a calculation. In
    memory, on one connection; two writers at once need `path` — a file, a connection each."""

    def __init__(self, monkeypatch, path: Path | None = None):
        self.monkeypatch = monkeypatch
        options = {"connect_args": {"check_same_thread": False}, **({} if path else {"poolclass": StaticPool})}
        self.engine = create_engine(f"sqlite+pysqlite:///{path or ':memory:'}", **options)
        event.listen(self.engine, "connect", lambda connection, _: connection.execute("PRAGMA foreign_keys=ON"))
        create_schema(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False, class_=Session)
        for name, unit in FACTORIES.items():
            monkeypatch.setattr(app.state, name, lambda unit=unit: unit(self.sessions), raising=False)
        monkeypatch.setattr(app.state, "kitset_sheets_reader", FakeSheets(), raising=False)
        monkeypatch.setitem(app.dependency_overrides, shop_now, lambda: NOW)
        monkeypatch.setitem(app.dependency_overrides, shop_today, lambda: NOW.date())
        self.act_as("superadmin")
        self.client = TestClient(app)
        assert self.client.post("/api/techcards/kitsets/load", json={"url": CALC}).status_code == 200

    def act_as(self, level: str) -> None:
        principal = Principal(
            actor=Actor(id=UUID("40000000-0000-0000-0000-000000000001"), name="Сотрудник", department="Производство"),
            email="someone@example.test", roles=frozenset({level}), admin_mode=level == ADMIN_MODE_LEVEL,
            permissions={section: mode.value for section, mode in LEVEL_SEED.get(level, {}).items()},
        )
        self.monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: principal)

    def draft(self, index: str = "КБ1", project: str = PROJECT) -> dict:
        """A card with a built, not issued ETK."""
        card = self.client.post(CARDS, json={
            "project": project, "item_index": index, "product_name": "Жгут", "source_calculation": "",
        }).json()
        built = self.client.put(f"{CARDS}/{card['id']}/etk", json={"version": card["version"], "document": DOCUMENT})
        assert built.status_code == 200, built.text
        return built.json()

    def issue(self, card: dict):
        return self.client.post(f"{CARDS}/{card['id']}/issue", json={"version": card["version"]})

    def issued(self, index: str = "КБ1", project: str = PROJECT) -> dict:
        answer = self.issue(self.draft(index, project))
        assert answer.status_code == 200, answer.text
        return answer.json()

    def everything(self) -> dict[str, list[str]]:
        """Every row of every table: «ничего не изменилось» without naming what could have."""
        with self.engine.connect() as connection:
            return {name: sorted(repr(tuple(row)) for row in connection.execute(select(table)))
                    for name, table in Base.metadata.tables.items()}

    def revisions(self) -> set[str]:
        return set(self.everything()["techcard_revisions"])

    def td_kits(self) -> set[UUID]:
        """By id: a new revision annuls the active kit, its row stays."""
        with self.sessions() as session:
            return set(session.scalars(select(TdIssueRow.id)))

    def add_td_kit(self, card: dict, status: str) -> None:
        """A ТД kit of the card as the base has them; from a draft ETK (revision 0) — as before 10.12.2026."""
        with self.sessions() as session:
            session.add(TdIssueRow(
                id=uuid4(), version=1, project_card_id=UUID(card["id"]), change_no=0, sequence_no=77, org_code="ФРАК",
                method_code="85", litera="", status=status, etk_revision=card["revision"], snapshot={"revision": card["revision"]},
                signatories={}, notice_no="", reason="", created_at=NOW, created_by="Технолог", workshop="", site="",
            ))
            session.commit()

    def count(self, model) -> int:
        with self.sessions() as session:
            return session.scalar(select(func.count()).select_from(model))


@pytest.fixture()
def env(monkeypatch):
    env = Env(monkeypatch)
    yield env
    env.engine.dispose()


# ── Выданная ЭТК держит проект ───────────────────────────────────────────


@pytest.mark.parametrize("level", ["pm", "tech_lead", ADMIN_MODE_LEVEL, "superadmin"])
def test_a_project_with_an_issued_etk_is_refused_for_every_level_and_nothing_changes(env, level):
    env.issued("КБ1")
    env.draft("КБ2")
    before = env.everything()
    assert before["techcard_revisions"] and before["td_issues"]  # the issue wrote its revision and the ТД kit
    env.act_as(level)

    refused = env.client.delete(URL)

    assert refused.status_code == 409
    assert refused.json()["detail"] == (
        "У проекта 708К.4 есть выданные ЭТК: 1 (КБ1), их хранят 5\u00a0лет — удалить нельзя. Вместо удаления проект закрывают: "
        "этап ▾ → «Отгружено», если заказ выполнен, или «Отменён» — он уходит в «Закрытые».")
    assert env.everything() == before


def test_the_card_says_beforehand_what_the_delete_answers_word_for_word(env):
    env.issued("КБ1")
    env.issued("КБ2")
    with env.sessions() as session:  # the kits the issue opened: one approved, one annulled — both are issued documents
        first, second = session.scalars(select(TdIssueRow).order_by(TdIssueRow.sequence_no))
        first.status, second.status = "active", "annulled"
        session.commit()

    card = env.client.get(URL).json()

    assert card["delete_holds"] == ["выданные ЭТК (2)", "выпуски ТД (2)"]
    assert card["delete_refusal"].startswith(
        "У проекта 708К.4 есть выданные ЭТК: 2 (КБ1, КБ2) и выпуски ТД: 2, их хранят 5\u00a0лет — удалить нельзя. Вместо удаления ")
    assert card["delete_refusal"].count("Вместо удаления") == 1
    assert env.client.delete(URL).json()["detail"] == card["delete_refusal"]


def test_many_kbs_are_named_in_shop_order_and_cut_to_five():
    [hold] = project_holds(["КБ10", "КБ2", "КБ1", "КБ7", "КБ3", "КБ4", "КБ5"], [])
    assert hold.short == "выданные ЭТК (7)"
    assert "7 (КБ1, КБ2, КБ3, КБ4, КБ5 и ещё 2)" in project_refusal(PROJECT, [hold])
    assert project_holds([], []) == []


@pytest.mark.parametrize("status", ["signing", "active", "annulled"])
def test_a_td_kit_of_a_draft_etk_holds_the_project_by_itself(env, status):
    """Until 10.12.2026 a kit could be approved from a draft ETK: the ETK has no mark of an issue, the kit is a document."""
    env.add_td_kit(env.draft("КБ1"), status)
    env.draft("КБ2")
    before = env.everything()

    card = env.client.get(URL).json()
    refused = env.client.delete(URL)

    assert card["delete_holds"] == ["выпуски ТД (1)"]
    assert refused.status_code == 409 and refused.json()["detail"] == card["delete_refusal"]
    assert card["delete_refusal"].startswith("У проекта 708К.4 есть выпуски ТД: 1 (КБ1), их хранят 5\u00a0лет — удалить нельзя.")
    assert env.everything() == before


@pytest.mark.parametrize("trace", ["status", "issued_at", "revision", "revision_row"])
def test_any_trace_of_an_issue_holds_the_project(env, trace):
    card_id = UUID(env.draft()["id"])
    with env.sessions() as session:
        if trace == "revision_row":
            session.add(TechcardRevisionRow(
                id=uuid4(), project_card_id=card_id, revision=1, reason="Первая выдача", actor_name="Технолог",
                occurred_at=NOW, document=DOCUMENT, source="manual", diff=None,
            ))
        else:
            value = {"status": "Выдана", "issued_at": NOW, "revision": 1}[trace]
            row = session.get(ProjectTechcardRow, card_id)
            setattr(row, trace, value)
            if trace == "issued_at":
                row.issued_local = NOW.replace(tzinfo=None)      # момент выдачи без штампа база не хранит (0271)
        session.commit()

    refused = env.client.delete(URL)

    assert refused.status_code == 409 and "КБ1" in refused.json()["detail"]
    assert env.count(ProjectTechcardRow) == 1


@pytest.mark.parametrize("written", ["708K.4", "708 к.4"])
def test_the_number_is_compared_normalised_and_a_neighbour_does_not_hold(env, written):
    env.issued("КБ1", project="708К.41")
    assert env.client.get(URL).json()["delete_holds"] == []
    env.issued("КБ1", project=written)  # Latin K, a space: the same project
    assert env.client.delete(URL).status_code == 409


@pytest.mark.parametrize(("issued", "status"), [(True, 409), (False, 200)])
def test_a_card_stored_without_its_project_key_is_found_by_the_number(env, issued, status):
    """`techcard_projects.project_key` is NULL for a row written past the ORM: it still holds, a draft one still goes."""
    env.issued("КБ1") if issued else env.draft("КБ1")
    with env.sessions() as session:
        session.execute(update(ProjectTechcardRow).values(project_key=None))
        session.commit()
    assert bool(env.client.get(URL).json()["delete_holds"]) is issued
    assert env.client.delete(URL).status_code == status
    assert env.count(ProjectTechcardRow) == int(issued)


def test_a_kb_off_the_order_or_gone_from_the_calculation_still_holds(env):
    env.issued("КБ1")
    version = env.client.get(URL).json()["version"]
    off = env.client.post(f"{URL}/kb/КБ1/exclude", json={"reason": "заказчик убрал позицию", "version": version})
    assert off.status_code == 200, off.text
    assert env.client.delete(URL).status_code == 409

    sheets = calc_sheets()
    app.state.kitset_sheets_reader = FakeSheets({name: [row for row in rows if "кб1" not in [cell.lower() for cell in row]]
                                                 for name, rows in sheets.items()})
    assert env.client.post("/api/techcards/kitsets/load", json={"url": CALC, "number": PROJECT}).status_code == 200
    # A КБ gone from the calculation stays in the card, off the order (27.12.2026)…
    assert [(item["index"], bool(item["excluded"])) for item in env.client.get(URL).json()["assemblies"]] == [
        ("КБ2", False), ("КБ1", True)]
    assert env.client.delete(URL).status_code == 409

    # …a card refreshed before that does not list it at all: its ETK holds the project all the same.
    with app.state.techcards_uow_factory() as uow:
        card = uow.kitsets.get(PROJECT)
        uow.kitsets.save(replace(card, assemblies=card.assemblies[:1], version=card.version + 1))
        uow.commit()
    assert [item["index"] for item in env.client.get(URL).json()["assemblies"]] == ["КБ2"]
    refused = env.client.delete(URL)
    assert refused.status_code == 409 and "1 (КБ1)" in refused.json()["detail"]
    assert env.count(TechcardRevisionRow) == 1


def test_an_etk_issued_between_the_check_and_the_delete_stops_the_whole_delete(monkeypatch, tmp_path):
    """Two writers. SQLite has no project lock, so the issue really commits after the check: the DELETE does not match an
    issued card and the project stays whole (PostgreSQL: test_card_delete_postgres.py)."""
    env = Env(monkeypatch, tmp_path / "project.db")
    draft = env.draft("КБ1")
    env.draft("КБ2")
    seen = {}
    check = SqlAlchemyTechcardRepository.project_holds

    def check_then_issue(self, project):
        holds = check(self, project)
        seen["issue"] = env.issue(draft)
        seen["after"] = env.everything()
        return holds

    monkeypatch.setattr(SqlAlchemyTechcardRepository, "project_holds", check_then_issue)
    refused = env.client.delete(URL)

    assert seen["issue"].status_code == 200
    assert refused.status_code == 409
    assert env.everything() == seen["after"]
    assert env.count(TechcardRevisionRow) == 1
    env.engine.dispose()


@pytest.mark.parametrize("document", ["etk", "td"])
def test_the_repository_itself_does_not_delete_an_issued_card_even_without_foreign_keys(env, document):
    """Called past the check — a script, a caller written later; a local SQLite base has no foreign keys switched on."""
    env.issued("КБ1") if document == "etk" else env.add_td_kit(env.draft("КБ1"), "annulled")
    env.draft("КБ2")
    with env.engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 0
    before = env.everything()
    with pytest.raises(StaleDataError), SqlAlchemyTechcardsUnitOfWork(env.sessions) as uow:
        uow.techcards.delete_project(PROJECT)
        uow.commit()
    assert env.everything() == before


# ── Без выданных ЭТК — как раньше ────────────────────────────────────────


@pytest.mark.parametrize("level", ["pm", "superadmin"])
def test_a_project_with_drafts_only_is_deleted_as_before(env, level):
    draft = env.draft("КБ1")
    key = operation_key(draft["document"]["operations"][0])
    sketch = env.client.put(f"{CARDS}/{draft['id']}/sketches/{key}", json={
        "file_name": "эскиз.png", "content_type": "image/png", "content_base64": PNG})
    assert sketch.status_code == 200, sketch.text
    env.add_td_kit(draft, "draft")
    env.client.post(f"{URL}/techcards/КБ2", json={})  # opened in the generator, never built
    env.act_as(level)
    card = env.client.get(URL).json()
    assert (card["delete_holds"], card["delete_refusal"]) == ([], "")

    deleted = env.client.delete(URL)

    assert deleted.status_code == 200, deleted.text
    res = deleted.json()["res"]
    assert res["cards"] == {"cards": 2, "revisions": 0, "td_issues": 1}
    assert (res["project"], res["deleted"], res["erp"], res["gp"]) == (PROJECT, 3, {"Проекты": 1}, {"deleted": 2, "kept": 0})
    left = env.everything()
    assert not any(left[name] for name in ("techcard_kitsets", "techcard_projects", "techcard_operation_sketches", "td_issues"))
    with env.sessions() as session:
        [row] = session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "techcards.kitset_deleted"))
    assert row.details == {"project": PROJECT, "lines": "3", "cards": "2"}


def test_the_right_to_delete_is_still_projects_edit(env):
    env.act_as("commercial")  # «Проекты» on view
    assert env.client.delete(URL).status_code == 403


# ── Другие пути: ревизию ЭТК не удаляет ни один ──────────────────────────


def test_the_card_and_draft_routes_refuse_an_issued_etk_to_the_superadministrator(env):
    card = env.issued()
    body = {"version": card["version"]}
    before = env.everything()

    whole = env.client.request("DELETE", f"{CARDS}/{card['id']}", json=body)
    draft = env.client.request("DELETE", f"{CARDS}/{card['id']}/etk", json=body)

    assert whole.status_code == 422 and "она выдавалась" in whole.json()["detail"]
    assert draft.status_code == 422 and "Выданную ЭТК удалить нельзя" in draft.json()["detail"]
    assert env.everything() == before


def test_removing_a_sketch_of_an_issued_etk_adds_a_revision_and_takes_none(env):
    card = env.issued()
    key = operation_key(card["document"]["operations"][0])
    url = f"{CARDS}/{card['id']}/sketches/{key}"
    assert env.client.put(url, json={"file_name": "эскиз.png", "content_type": "image/png", "content_base64": PNG}).status_code == 200
    before = env.revisions()
    assert env.client.delete(url).json()["deleted"] == 1
    assert env.revisions() > before


def test_no_delete_route_of_the_techcards_takes_a_revision(env):
    """Every DELETE route under /api/techcards — one added later too — called by the superadministrator on a project with
    an issued ETK: whatever it answers, the revisions and the ТД kits that were there are still there."""
    card = env.issued()
    document = env.client.post(f"{URL}/documents", json={
        "index": "КБ1", "file_name": "Чертёж.pdf", "content_b64": base64.b64encode(b"%PDF-1.4 test").decode()}).json()["res"]
    known = {"card_id": card["id"], "project": PROJECT, "index": "КБ1", "document_id": document["id"],
             "operation_key": operation_key(card["document"]["operations"][0])}
    before, kits = env.revisions(), env.td_kits()
    assert before and kits
    called = {}
    for route, methods in app.openapi()["paths"].items():
        if "delete" not in methods or not route.startswith("/api/techcards"):
            continue
        path = re.sub(r"\{(\w+)\}", lambda name: quote(str(known.get(name[1], uuid4())), safe=""), route)
        answer = env.client.request("DELETE", path, params={"project": PROJECT, "item_index": "КБ1"},
                                    json={"version": env.client.get(f"{CARDS}/{card['id']}").json()["version"]})
        called[route] = answer.status_code
        assert answer.status_code < 500, f"{route} did not run ({answer.text}) — wire what it needs in FACTORIES"
        assert env.revisions() >= before and env.td_kits() >= kits, route
    assert called["/api/techcards/kitsets/{project}"] == 409
    assert called["/api/techcards/projects/{card_id}"] == called["/api/techcards/projects/{card_id}/etk"] == 422
    assert len(called) >= 10  # the routes were found at all


def test_no_code_deletes_the_documents_and_the_database_refuses_to_drop_their_card():
    """Mass deletes go past the routes. No script, workflow or repository deletes revision rows or a ТД kit past its
    draft; whole tables are emptied in one place only, and it refuses a server that has the documents
    (test_card_delete_postgres.py). A card cannot be dropped from under them (FK RESTRICT). Migrations are not read."""
    root = Path(__file__).parents[3]
    files = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8", errors="replace")
             for folder in ("backend/app", "scripts", "deploy") for path in (root / folder).rglob("*")
             if path.suffix in {".py", ".sh", ".sql", ".ps1", ".mjs"}}
    assert len(files) > 300

    def with_(pattern: str) -> list[str]:
        return [name for name, source in files.items() if re.search(pattern, source)]

    assert with_(r"""delete\(\s*TechcardRevisionRow|(?i:delete\s+from)\s+["']?(?:techcard_revisions|td_issues)\b""") == []
    # The names may come from a variable: every whole-table statement counts, whatever it is applied to.
    assert with_(r"\bTRUNCATE\b|\.drop_all\(|(?i:\bdrop\s+table\b)|(?i:delete\s+from)\s+[\"']?\{") == ["scripts/sqlite_to_postgres.py"]
    assert with_(r"delete\(\s*TdIssueRow") == ["backend/app/modules/techcards/infrastructure.py"]  # drafts, tested above
    for documents in (TechcardRevisionRow, TdIssueRow):
        [key] = documents.__table__.c.project_card_id.foreign_keys
        assert (key.target_fullname, key.ondelete) == ("techcard_projects.id", "RESTRICT")
