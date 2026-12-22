"""«ЭТК: правка размеров» (`etksizes`, owner 20.11.2026, Слава): the setter corrects the strip sizes of a wire cut in an
ETK — a new revision «правка наладчика: …» and the technologist told, as the machine card's correction does; no other
field, no other operation; «Техкарты проектов» on edit may do it too."""

from datetime import datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import ProjectTechcard, TechcardStatus, operation_key
from app.shared.clock import moscow_now
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import OutboxMessageRow, create_schema
from tests.factories import Actor

NOW = datetime(2026, 12, 3, 10, 0)
SETTER = Actor(id=UUID("10000000-0000-0000-0000-0000000000aa"), name="Слава", department="Производство")
CUT = {"type": "cutWireStrip", "code": "CUT_WIRE", "position": 1, "connector": "",
       "fields": {"strip": {"a": True, "b": False, "lenA": "5", "lenB": "", "modeA": "full", "modeB": ""}},
       "card": {"name": "Резка провода", "steps": [{"number": "1", "kind": "Операция", "text": "Отрезать провод",
                                                    "tolerance": ""}], "tooling": [], "safety": [], "defects": []}}
CRIMP = {**CUT, "type": "crimp", "code": "CRIMP", "position": 2, "fields": {}}


@pytest.fixture()
def etk_api():
    engine = create_engine("sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    app.state.techcards_uow_factory = lambda: SqlAlchemyTechcardsUnitOfWork(sessions)
    app.dependency_overrides[moscow_now] = lambda: NOW
    card = ProjectTechcard(
        id=uuid4(), version=1, project="708К.", item_index="КБ1", product_name="Жгут", source_calculation="",
        deadline=None, status=TechcardStatus.ISSUED, revision=1, document={"operations": [CUT, CRIMP]},
        manual_operation_keys=(), created_at=NOW, updated_at=NOW, issued_at=NOW)
    with sessions.begin() as session:
        SqlAlchemyTechcardRepository(session).save(card)
    yield TestClient(app), sessions, card
    app.dependency_overrides.pop(moscow_now, None)
    app.dependency_overrides.pop(authenticated_principal, None)
    del app.state.techcards_uow_factory
    engine.dispose()


def _as(permissions: dict[str, str]) -> None:
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=SETTER, email="slava@example.test", roles=frozenset({"operator"}), permissions=permissions)


def _url(card, operation=CUT) -> str:
    return f"/api/techcards/projects/{card.id}/operations/{operation_key(operation)}/sizes"


def test_the_setter_corrects_a_strip_a_new_revision_and_the_technologist_is_told(etk_api):
    client, sessions, card = etk_api
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.patch(_url(card), json={"version": 1, "strip_front_mm": "5,5"})
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2
    with sessions() as session:
        repository = SqlAlchemyTechcardRepository(session)
        stored = repository.get(card.id)
        assert stored.document["operations"][0]["fields"]["strip"]["lenA"] == "5.5"
        other = stored.document["operations"][1]
        assert {key: other[key] for key in CRIMP} == CRIMP, "the other operation stays"
        [revision] = [item for item in repository.revisions(card.id) if item.revision == 2]
        assert revision.reason == "правка наладчика: зачистка начала 5,00 → 5,50 мм"  # TC-10: both sides alike
        notice = session.scalar(select(OutboxMessageRow).where(OutboxMessageRow.topic == "notification.requested"))
        assert notice.payload["recipient_audiences"] == "technologist"
        assert notice.payload["title"] == "Правка ЭТК наладчиком"
        assert "Слава: ЭТК 708К., правка наладчика" in notice.payload["body"]

    again = client.patch(_url(card), json={"version": 2, "strip_front_mm": "5.50"})  # the same size: nothing written
    assert again.status_code == 200 and again.json()["revision"] == 2 and again.json()["version"] == 2


@pytest.mark.parametrize("body,detail", [
    ({"version": 1, "length_mm": "330"}, "только зачистка начала и конца"),
    ({"version": 1, "pull_front_mm": "7"}, "только зачистка начала и конца"),
    ({"version": 1, "diameter_mm": "0,5"}, "только зачистка начала и конца"),
    ({"version": 1, "strip_back_mm": "4"}, "Зачистка конца (сторона В): эта сторона провода не разделывается"),
    ({"version": 1, "strip_front_mm": "5,555"}, "0,01"),
    ({"version": 1, "strip_front_mm": "1E+30"}, "от 0 до 999,99 мм"),  # past quantize's precision: no 500
    ({"version": 1, "strip_front_mm": "Infinity"}, "от 0 до 999,99 мм"),
    ({"version": 1, "strip_front_mm": "NaN"}, "от 0 до 999,99 мм"),
    # 1000 itself is refused — the text says so, and names the side as the screen does (TC-16)
    ({"version": 1, "strip_front_mm": "1000"}, "Зачистка начала (сторона А): число от 0 до 999,99 мм"),
    ({"version": 1, "strip_front_mm": "-1"}, "от 0 до 999,99 мм"),
    ({"version": 1}, "Укажите размер"),
])
def test_only_the_strip_sizes_of_the_cut_are_written(etk_api, body, detail):
    client, _sessions, card = etk_api
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.patch(_url(card), json=body)
    assert response.status_code == 422 and detail in response.json()["detail"]


def test_an_unknown_field_is_refused_and_another_operation_has_no_sizes(etk_api):
    client, _sessions, card = etk_api
    _as({"techcards": "view", "etksizes": "edit"})
    unknown = client.patch(_url(card), json={"version": 1, "strip_front_mm": "6", "name": "Другое"})
    assert unknown.status_code == 422
    crimp = client.patch(_url(card, CRIMP), json={"version": 1, "strip_front_mm": "6"})
    assert crimp.status_code == 422 and "резки провода" in crimp.json()["detail"]
    stale = client.patch(_url(card), json={"version": 7, "strip_front_mm": "6"})
    assert stale.status_code == 422 and "изменилась" in stale.json()["detail"]


@pytest.mark.parametrize("permissions,status", [
    ({}, 403),  # nothing — the techcards router does not open
    ({"etksizes": "edit"}, 403),  # the ETK itself is not open without «Техкарты проектов»
    ({"techcards": "view"}, 403),
    ({"techcards": "view", "etksizes": "view"}, 403),
    ({"erptctpl": "view", "etksizes": "edit"}, 403),  # a template reader never edits a project ETK
    ({"tcgen": "edit", "etksizes": "edit"}, 403),
    ({"techcards": "view", "etksizes": "edit"}, 200),
    ({"techcards": "edit"}, 200),  # the technologist may do it too
])
def test_who_corrects_the_sizes(etk_api, permissions, status):
    client, _sessions, card = etk_api
    _as(permissions)
    assert client.patch(_url(card), json={"version": 1, "strip_front_mm": "6"}).status_code == status


def test_the_whole_operation_edit_stays_the_technologists(etk_api):
    client, _sessions, card = etk_api
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.put(f"/api/techcards/projects/{card.id}/operations/{operation_key(CUT)}",
                          json={"version": 1, "operation": CUT})
    assert response.status_code == 403


# ── TC-02 (walkthrough 21.12.2026): a strip is more than nothing and shorter than the wire ──

def _issued_with(sessions, cut: dict):
    card = ProjectTechcard(
        id=uuid4(), version=1, project="713К.", item_index="КБ1", product_name="Жгут", source_calculation="",
        deadline=None, status=TechcardStatus.ISSUED, revision=1, document={"operations": [cut]},
        manual_operation_keys=(), created_at=NOW, updated_at=NOW, issued_at=NOW)
    with sessions.begin() as session:
        SqlAlchemyTechcardRepository(session).save(card)
    return card


LONG = {**CUT, "fields": {"lengthKd": "255.5мм", "strip": {"a": True, "b": True, "lenA": "5", "lenB": "4"}}}


@pytest.mark.parametrize("body,detail", [
    ({"version": 1, "strip_front_mm": "0"}, "Зачистка начала (сторона А): от 0,01 до 251,49 мм — длина реза 255,5 мм, другой конец — 4 мм"),
    ({"version": 1, "strip_front_mm": "300"}, "Зачистка начала (сторона А): от 0,01 до 251,49 мм — длина реза 255,5 мм, другой конец — 4 мм"),
    ({"version": 1, "strip_front_mm": "251,5"}, "до 251,49 мм"),
    # both ends at once: each against the other's new size
    ({"version": 1, "strip_front_mm": "200", "strip_back_mm": "60"}, "Зачистка начала (сторона А): от 0,01 до 195,49 мм"),
])
def test_a_strip_outside_the_cut_length_is_refused_with_the_range(etk_api, body, detail):
    client, sessions, _card = etk_api
    card = _issued_with(sessions, LONG)
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.patch(_url(card, LONG), json=body)
    assert response.status_code == 422 and detail in response.json()["detail"], response.text
    with sessions() as session:
        assert SqlAlchemyTechcardRepository(session).get(card.id).revision == 1  # no revision, no notice


def test_a_strip_inside_the_cut_length_is_written(etk_api):
    client, sessions, _card = etk_api
    card = _issued_with(sessions, LONG)
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.patch(_url(card, LONG), json={"version": 1, "strip_front_mm": "251,49"})
    assert response.status_code == 200 and response.json()["revision"] == 2, response.text


def test_zero_is_refused_without_a_cut_length_too(etk_api):
    client, _sessions, card = etk_api
    _as({"techcards": "view", "etksizes": "edit"})
    response = client.patch(_url(card), json={"version": 1, "strip_front_mm": "0"})
    assert response.status_code == 422 and response.json()["detail"] == "Зачистка начала (сторона А): число от 0,01 до 999,99 мм"


@pytest.mark.parametrize("stored_a", ["0", "255.5"])
def test_an_old_out_of_range_end_never_blocks_the_other_end(etk_api, stored_a):
    """Review of #1544: only a side whose size changes is checked; an old card with one end 0 or the whole length still lets the
    setter correct the other end (sent alone or with the old value of the first end)."""
    client, sessions, _card = etk_api
    legacy = {**CUT, "fields": {"lengthKd": "255.5мм", "strip": {"a": True, "b": True, "lenA": stored_a, "lenB": "4"}}}
    card = _issued_with(sessions, legacy)
    _as({"techcards": "view", "etksizes": "edit"})
    alone = client.patch(_url(card, legacy), json={"version": 1, "strip_back_mm": "5"})
    assert alone.status_code == 200 and alone.json()["revision"] == 2, alone.text
    both = client.patch(_url(card, legacy), json={"version": 2, "strip_front_mm": stored_a.replace(".", ","), "strip_back_mm": "6"})
    assert both.status_code == 200 and both.json()["revision"] == 3, both.text
    wrong = client.patch(_url(card, legacy), json={"version": 3, "strip_back_mm": "300"})
    assert wrong.status_code == 422 and wrong.json()["detail"].startswith("Зачистка конца (сторона В): от 0,01 до 255,49 мм")
