"""«Компетенции» одним сохранением: правки нескольких монтажников пишутся вместе, чужая правка не затирается."""

from uuid import UUID

from sqlalchemy import select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.persistence import AuditEventRow
from tests.factories import Actor
from tests.production.test_api import production_api  # noqa: F401 — фикстура

SECOND_ID = UUID("10000000-0000-0000-0000-000000000003")


def _second_operator():
    with app.state.production_uow_factory() as uow:
        uow.session.add(IdentityUserRow(
            id=SECOND_ID, login="second", email="second@example.test", name="Смирнова Елена", department="Производство",
            role="staff", site="ЦАР", active=True, shop_worker=True,
        ))
        uow.commit()


def _skills(client):
    rows = client.get("/api/production/skills").json()["skills"]
    return sorted((row["operator_id"], row["operation_code"], row["allowed"], row["stars"], row["coefficient"]) for row in rows)


def test_saves_two_operators_in_one_request(production_api):
    client, operator_id = production_api
    _second_operator()

    saved = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [], "skills": [
            {"operation_code": "INS_WRAP", "allowed": True, "stars": 2, "coefficient": "1.2"},
        ]},
        {"operator_id": str(SECOND_ID), "expected": [], "skills": [
            {"operation_code": "INS_TUT", "allowed": True, "stars": 0, "coefficient": "1"},
        ]},
    ]})

    assert saved.status_code == 204, saved.text
    assert _skills(client) == [
        (str(operator_id), "INS_WRAP", True, 2, "1.200000"),
        (str(SECOND_ID), "INS_TUT", True, 0, "1.000000"),
    ]
    with app.state.production_uow_factory() as uow:
        events = uow.session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == "production.skills_replaced")).all()
    assert len(events) == 2


def test_refuses_everything_when_another_computer_changed_one_operator(production_api):
    client, operator_id = production_api
    _second_operator()
    # Другой компьютер успел записать Смирновой INS_TUT.
    client.put(f"/api/production/skills/{SECOND_ID}", json={"skills": [
        {"operation_code": "INS_TUT", "allowed": True, "stars": 3, "coefficient": "1"},
    ]})
    before = _skills(client)

    refused = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [], "skills": [
            {"operation_code": "INS_WRAP", "allowed": True, "stars": 2, "coefficient": "1.2"},
        ]},
        {"operator_id": str(SECOND_ID), "expected": [], "skills": [
            {"operation_code": "CUT", "allowed": False, "stars": 0, "coefficient": "1"},
        ]},
    ]})

    assert refused.status_code == 409, refused.text
    assert "Смирнова Елена" in refused.json()["detail"]
    assert "Оператор" not in refused.json()["detail"].split(":")[1]
    assert _skills(client) == before


def test_expected_matches_whatever_the_screen_was_shown(production_api):
    client, operator_id = production_api
    client.put(f"/api/production/skills/{operator_id}", json={"skills": [
        {"operation_code": "CUT", "allowed": True, "stars": 4, "coefficient": "1.25"},
    ]})
    shown = client.get("/api/production/skills").json()["skills"]

    saved = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [
            {key: row[key] for key in ("operation_code", "allowed", "stars", "coefficient")} for row in shown
        ], "skills": [
            {"operation_code": "CUT", "allowed": True, "stars": 5, "coefficient": "1.25"},
        ]},
    ]})

    assert saved.status_code == 204, saved.text
    assert _skills(client) == [(str(operator_id), "CUT", True, 5, "1.250000")]


def test_refuses_bad_values_and_unknown_people(production_api):
    client, operator_id = production_api

    twelve_hundred = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [], "skills": [
            {"operation_code": "CUT", "allowed": True, "stars": 1, "coefficient": "120"},
        ]},
    ]})
    stranger = client.put("/api/production/skills", json={"operators": [
        {"operator_id": "10000000-0000-0000-0000-0000000000ff", "expected": [], "skills": []},
    ]})
    twice = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [], "skills": []},
        {"operator_id": str(operator_id), "expected": [], "skills": []},
    ]})

    assert twelve_hundred.status_code == 422
    assert stranger.status_code == 422 and "справочнике" in stranger.json()["detail"]
    assert twice.status_code == 422 and "дважды" in twice.json()["detail"]
    assert _skills(client) == []


def test_a_fitter_without_production_rights_cannot_save(production_api):
    client, operator_id = production_api
    app.dependency_overrides[authenticated_principal] = lambda: Principal(
        actor=Actor(id=operator_id, name="Оператор", department="Производство"),
        email="operator@example.test", roles=frozenset({"operator"}), permissions={"myops": "edit"},
    )

    refused = client.put("/api/production/skills", json={"operators": [
        {"operator_id": str(operator_id), "expected": [], "skills": [
            {"operation_code": "CUT", "allowed": True, "stars": 5, "coefficient": "2"},
        ]},
    ]})

    assert refused.status_code == 403, refused.text
    with app.state.production_uow_factory() as uow:
        assert uow.skills.list() == []
