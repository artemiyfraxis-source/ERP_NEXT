"""Вход по PIN — для сотрудников цеха и склада, не для администраторов — и «Режим админа» (SUPPLYMAP Portal.gs
portalLogin / portalToggleAdmin, Staff.gs portalStaffGet `pinSet` / portalStaffSave `pin`). Сколько неверных PIN закрывают
вход — test_login_limits.py."""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.identity.application import LOGIN_FAIL_LIMIT, PIN_BAD
from app.modules.identity.domain import (
    ADMIN_MODE_EMAIL,
    IdentityUser,
    IdentityValidationError,
    assigned_pin,
    hash_password,
    hash_pin,
    new_pin,
    simple_pin,
    validate_pin,
)
from app.modules.identity.infrastructure import (
    IdentityCredentialRow,
    IdentityUserRow,
    SqlAlchemyIdentityUnitOfWork,
    provision_user,
    seed_level_matrix,
)
from app.modules.requests.api import moscow_now
from app.shared.persistence import AuditEventRow, create_schema


NOW = datetime(2026, 9, 29, 10, 0)
ADMIN_ID = UUID("40000000-0000-0000-0000-000000000001")
BUYER_ID = UUID("40000000-0000-0000-0000-000000000002")
NEWBIE_ID = UUID("40000000-0000-0000-0000-000000000003")
VICTOR_ID = UUID("40000000-0000-0000-0000-000000000004")
GONE_ID = UUID("40000000-0000-0000-0000-000000000005")


# ── Domain ─────────────────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("pin", ["123456", "1234567", "12345678"])
def test_pin_policy_accepts_six_to_eight_digits(pin):
    assert validate_pin(pin) == pin


@pytest.mark.parametrize("pin", ["", "12345", "123456789", "12a456", "１２３４５６"])
def test_pin_policy_rejects_the_rest(pin):
    with pytest.raises(IdentityValidationError, match="PIN — 6–8 цифр."):
        validate_pin(pin)


def test_new_pin_is_six_digits_without_leading_zero():
    for _ in range(200):
        pin = new_pin()
        assert len(pin) == 6 and pin.isdigit() and pin[0] != "0" and not simple_pin(pin)


@pytest.mark.parametrize("pin", ["123456", "12345678", "654321", "890123", "210987", "111111", "00000000", "121212", "1212121", "123123", "12312312"])
def test_a_simple_pin_is_not_given_to_anyone(pin):
    with pytest.raises(IdentityValidationError, match="Слишком простой PIN"):
        assigned_pin(pin)


@pytest.mark.parametrize("pin", ["135790", "246802", "112233", "123465", "198211", "121213", "13572468"])
def test_other_pins_are(pin):
    assert assigned_pin(f" {pin} ") == pin


def test_pin_is_stored_as_argon2id():
    assert hash_pin("123456").startswith("$argon2id$")


# ── HTTP ───────────────────────────────────────────────────────────────────────────────────────────


def _user(user_id: UUID, login: str, role: str, *, email: str | None = None, active: bool = True) -> IdentityUser:
    return IdentityUser(
        id=user_id, login=login, email=email or f"{login}@example.test", name=login.title(), department="Цех",
        role=role, site=None, active=active,
    )


@pytest.fixture()
def pin_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as session:
        provision_user(session, _user(ADMIN_ID, "admin", "admin"), hash_password("admin-password"),
                       pin_hash=hash_pin("99887766"))
        provision_user(session, _user(BUYER_ID, "buyer", "buyer"), hash_password("buyer-password"),
                       pin_hash=hash_pin("123456"))
        provision_user(session, _user(NEWBIE_ID, "newbie", "staff"), hash_password("newbie-password"))
        provision_user(session, _user(VICTOR_ID, "victor", "pm", email=ADMIN_MODE_EMAIL),
                       hash_password("victor-password"), pin_hash=hash_pin("24681357"))
        provision_user(session, _user(GONE_ID, "gone", "staff", active=False), hash_password("gone-password"),
                       pin_hash=hash_pin("111111"))
        seed_level_matrix(session)
        session.commit()
    app.state.identity_uow_factory = lambda: SqlAlchemyIdentityUnitOfWork(sessions)
    app.state.cookie_secure = False
    clock = {"now": NOW}
    app.state.identity_clock = lambda: clock["now"]
    app.dependency_overrides[moscow_now] = lambda: clock["now"]
    yield sessions, clock
    app.dependency_overrides.pop(moscow_now, None)
    for name in ("identity_uow_factory", "cookie_secure", "identity_clock"):
        delattr(app.state, name)
    engine.dispose()


def _pin(client: TestClient, who: str | UUID, pin: str):
    return client.post("/api/auth/pin-login", json={"who": str(who), "pin": pin})


def _signed_in(login: str) -> TestClient:
    """By login and password, as administrators do."""
    client = TestClient(app)
    response = client.post("/api/auth/login", json={"login": login, "password": f"{login}-password"})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = client.cookies.get("erp_csrf")
    return client


def _events(sessions, event_type: str) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)))


def test_login_list_has_active_staff_names_only(pin_api):
    body = TestClient(app).get("/api/auth/login-staff").json()
    assert [row["name"] for row in body["staff"]] == ["Buyer", "Newbie"]  # whom a PIN signs in: no administrators
    # Open before sign-in and reachable from the internet (SHELL-18): no department, login or e-mail.
    assert all(set(row) == {"id", "name"} for row in body["staff"])
    assert "gone" not in str(body) and "Цех" not in str(body)


def test_pin_login_by_picked_employee_opens_a_session(pin_api):
    sessions, _ = pin_api
    client = TestClient(app)
    assert _pin(client, BUYER_ID, "123456").status_code == 200  # a PIN given before the rule of simple ones still works
    me = client.get("/api/auth/me").json()
    assert me["user"]["id"] == str(BUYER_ID)
    # The session carries the access level (buyer → Технический руководитель).
    assert me["roles"] == ["tech_lead"] and me["access_level"] == "tech_lead"
    assert me["role_label"] == "Технический руководитель"
    assert me["can_admin_mode"] is False and me["admin_mode"] is False
    [event] = _events(sessions, "identity.login_succeeded")
    assert event.details["method"] == "pin"
    with sessions() as session:
        assert session.get(IdentityUserRow, BUYER_ID).seen_at is not None


def test_pin_login_by_email_is_the_fallback(pin_api):
    assert _pin(TestClient(app), "Buyer@Example.test", "123456").status_code == 200


def test_wrong_pin_and_unknown_employee_answer_alike(pin_api):
    sessions, _ = pin_api
    client = TestClient(app)
    wrong = _pin(client, BUYER_ID, "654321")
    unknown = _pin(client, "40000000-0000-0000-0000-00000000ffff", "654321")
    inactive = _pin(client, GONE_ID, "111111")
    assert wrong.status_code == unknown.status_code == inactive.status_code == 401
    assert wrong.json() == unknown.json() == inactive.json() == {"detail": PIN_BAD}
    assert PIN_BAD == (
        "Неверный сотрудник или PIN. Проверьте, кто выбран, и введите PIN ещё раз. "
        "Забыли PIN — новый назначит администратор."
    )
    failed = _events(sessions, "identity.login_failed")
    assert len(failed) == 3 and all(event.details["method"] == "pin" for event in failed)


def test_a_pin_not_assigned_is_answered_like_a_wrong_one_and_the_journal_says_why(pin_api):
    sessions, _ = pin_api
    response = _pin(TestClient(app), NEWBIE_ID, "135790")
    assert response.status_code == 401 and response.json() == {"detail": PIN_BAD}
    [failed] = _events(sessions, "identity.login_failed")
    assert failed.aggregate_id == NEWBIE_ID and failed.details["reason"] == "PIN не назначен"


@pytest.mark.parametrize("who", [BUYER_ID, NEWBIE_ID, ADMIN_ID, "stranger@example.test"])
@pytest.mark.parametrize("pin", ["", "12345", "123456789", "12a456", "１２３４５６"])
def test_what_is_no_pin_is_not_an_attempt_whoever_it_is_for(pin_api, who, pin):
    """An empty PIN used to be «я не знаю свой PIN»: the mode is gone, the PIN comes from the administrator."""
    sessions, _ = pin_api
    response = _pin(TestClient(app), who, pin)
    assert response.status_code == 422 and response.json() == {"detail": "Введите PIN — 6–8 цифр."}
    assert _events(sessions, "identity.login_failed") == []


# ── Администраторы — только по логину и паролю ──────────────────────────────────────────────────────


@pytest.mark.parametrize(("who", "pin", "login"), [(ADMIN_ID, "99887766", "admin"), (VICTOR_ID, "24681357", "victor")])
def test_an_administrators_right_pin_is_a_wrong_one(pin_api, who, pin, login):
    """A superadministrator, and the account that may switch «Режим админа» on: refused, counted and closed like any wrong
    PIN — the answer does not tell a right one."""
    sessions, _ = pin_api
    right, wrong = _pin(TestClient(app), who, pin), _pin(TestClient(app), who, "105382")
    assert right.status_code == wrong.status_code == 401 and right.json() == wrong.json() == {"detail": PIN_BAD}
    failed = _events(sessions, "identity.login_failed")
    assert [event.details["attempt"] for event in failed] == ["1", "2"]
    assert {event.details["reason"] for event in failed} == {"администраторы входят только по паролю"}
    for _ in range(LOGIN_FAIL_LIMIT - 2):
        assert _pin(TestClient(app), who, pin).status_code == 401
    assert _pin(TestClient(app), who, pin).status_code == 429
    assert _signed_in(login).get("/api/auth/me").status_code == 200


def test_an_employee_made_a_superadministrator_signs_in_by_password_from_then_on(pin_api):
    admin = _signed_in("admin")
    card = {"name": "Buyer", "department": "Цех", "site": "", "active": True}
    assert admin.put(f"/api/auth/staff/{BUYER_ID}", json={**card, "access_level": "superadmin"}).status_code == 200
    assert _pin(TestClient(app), BUYER_ID, "123456").status_code == 401
    assert "Buyer" not in str(TestClient(app).get("/api/auth/login-staff").json())
    assert _signed_in("buyer").get("/api/auth/me").json()["access_level"] == "superadmin"
    # The level is taken back — the PIN is good again.
    assert admin.put(f"/api/auth/staff/{BUYER_ID}", json={**card, "access_level": "operator"}).status_code == 200
    assert _pin(TestClient(app), BUYER_ID, "123456").status_code == 200


# ── «Сотрудники»: PIN назначает админ, видит статус ─────────────────────────────────────────────────


def test_staff_screen_shows_pin_status_and_sets_a_pin(pin_api):
    sessions, _ = pin_api
    admin = _signed_in("admin")
    rows = {row["login"]: row for row in admin.get("/api/auth/staff").json()["users"]}
    assert rows["buyer"]["pin_set"] is True and rows["newbie"]["pin_set"] is False
    assert {login: row["pin_sign_in"] for login, row in rows.items()} == {
        "admin": False, "victor": False, "buyer": True, "newbie": True, "gone": True,
    }
    assert "pin_hash" not in str(rows)

    bad = admin.put(f"/api/auth/staff/{NEWBIE_ID}", json={
        "name": "Newbie", "department": "Цех", "role": "staff", "site": "", "active": True, "pin": "1234",
    })
    assert bad.status_code == 422 and bad.json()["detail"] == "PIN — 6–8 цифр."
    simple = admin.put(f"/api/auth/staff/{NEWBIE_ID}", json={
        "name": "Newbie", "department": "Цех", "role": "staff", "site": "", "active": True, "pin": "7654321",
    })
    assert simple.status_code == 422 and simple.json()["detail"] == (
        "Слишком простой PIN: цифры подряд (123456) и повторы (111111, 121212) не подходят. Введите другой."
    )

    saved = admin.put(f"/api/auth/staff/{NEWBIE_ID}", json={
        "name": "Newbie", "department": "Цех", "role": "staff", "site": "", "active": True, "pin": "7604321",
    })
    assert saved.status_code == 200 and saved.json()["user"]["pin_set"] is True
    [event] = [e for e in _events(sessions, "identity.user_updated") if e.aggregate_id == NEWBIE_ID]
    assert event.details["pin"] == "назначен" and "7604321" not in str(event.details)
    assert _pin(TestClient(app), NEWBIE_ID, "7604321").status_code == 200


def test_admin_creates_an_employee_with_a_pin_and_no_password(pin_api):
    sessions, _ = pin_api
    admin = _signed_in("admin")
    created = admin.post("/api/auth/staff", json={
        "email": "kladov@example.test", "name": "Кладовщиков", "role": "receiver", "pin": "13572468",
    })
    assert created.status_code == 201, created.text
    assert created.json()["user"]["pin_set"] is True
    user_id = created.json()["user"]["id"]
    assert _pin(TestClient(app), user_id, "13572468").status_code == 200
    with sessions() as session:
        credential = session.get(IdentityCredentialRow, UUID(user_id))
        assert credential.pin_hash.startswith("$argon2id$")


# ── «Режим админа» (portalToggleAdmin) ─────────────────────────────────────────────────────────────


def test_admin_mode_is_only_for_the_god_mode_account(pin_api):
    buyer = _signed_in("buyer")
    response = buyer.post("/api/auth/admin-mode", json={"on": True})
    assert response.status_code == 403
    assert response.json()["detail"] == "Режим админа недоступен для этого аккаунта."


def test_admin_mode_lifts_the_session_to_the_level_admin_and_back(pin_api):
    sessions, _ = pin_api
    victor = _signed_in("victor")
    me = victor.get("/api/auth/me").json()
    assert me["roles"] == ["commercial"] and me["can_admin_mode"] is True and me["admin_mode"] is False
    assert victor.get("/api/auth/staff").status_code == 403

    on = victor.post("/api/auth/admin-mode", json={"on": True}).json()
    assert on["roles"] == ["admin"] and on["admin_mode"] is True
    assert on["role_label"] == "Администратор · режим"
    assert on["permissions"]["staffdir"] == "edit"
    assert victor.get("/api/auth/me").json()["admin_mode"] is True
    assert victor.get("/api/auth/staff").status_code == 200  # portalRealAdmin_: the admin mode counts
    assert victor.get("/api/auth/access").status_code == 200

    off = victor.post("/api/auth/admin-mode", json={"on": False}).json()
    assert off["roles"] == ["commercial"] and off["admin_mode"] is False
    assert off["role_label"] == "Коммерческое руководство"
    assert victor.get("/api/auth/staff").status_code == 403
    events = [e.details["event"] for e in _events(sessions, "identity.admin_mode_on")
              + _events(sessions, "identity.admin_mode_off")]
    assert events == ["Вход в режим админа", "Выход из режима админа"]
    with sessions() as session:
        stored = session.get(IdentityUserRow, VICTOR_ID)
        assert (stored.role, stored.access_level) == ("pm", "commercial")  # the stored level never changes


def test_admin_mode_belongs_to_the_session_and_expires_after_six_hours(pin_api):
    _, clock = pin_api
    victor = _signed_in("victor")
    victor.post("/api/auth/admin-mode", json={"on": True})
    other = _signed_in("victor")
    assert other.get("/api/auth/me").json()["admin_mode"] is False
    clock["now"] = NOW + timedelta(hours=6, minutes=1)
    assert victor.get("/api/auth/me").json()["admin_mode"] is False


# ── Migration ──────────────────────────────────────────────────────────────────────────────────────


def test_migration_marks_everyone_who_already_signed_in_as_seen(tmp_path):
    database = tmp_path / "identity.db"
    config = Config(Path(__file__).parents[2] / "alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database.as_posix()}")
    command.upgrade(config, "0065_procurement_supplier_order_documents")
    with sqlite3.connect(database) as connection:
        for user_id, login in ((BUYER_ID, "buyer"), (NEWBIE_ID, "newbie")):
            connection.execute(
                "INSERT INTO identity_users (id, login, email, name, department, role, site, active)"
                " VALUES (?, ?, ?, ?, 'Цех', 'staff', NULL, 1)",
                (user_id.hex, login, f"{login}@example.test", login),
            )
    with sqlite3.connect(database) as connection:
        connection.execute(
            "INSERT INTO audit_events (id, aggregate_id, event_type, actor_id, actor_name, actor_department,"
            " occurred_at, details) VALUES (?, ?, 'identity.login_succeeded', ?, 'Buyer', 'Цех',"
            " '2026-09-20 08:00:00', '{}')",
            ("50000000000000000000000000000001", BUYER_ID.hex, BUYER_ID.hex),
        )
    command.upgrade(config, "0066_identity_pin_admin_mode")
    with sqlite3.connect(database) as connection:
        seen = dict(connection.execute("SELECT login, seen_at FROM identity_users").fetchall())
    assert seen["buyer"] is not None and seen["newbie"] is None
    command.downgrade(config, "0065_procurement_supplier_order_documents")


def test_the_admin_mode_does_not_reach_a_superadministrators_password_and_pin(pin_api):
    victor = _signed_in("victor")
    assert victor.post("/api/auth/admin-mode", json={"on": True}).json()["admin_mode"] is True
    card = {"name": "Admin", "department": "Цех", "access_level": "superadmin", "site": "", "active": True}
    for secret in ({"password": "another-password"}, {"pin": "918273"}):
        refused = victor.put(f"/api/auth/staff/{ADMIN_ID}", json={**card, **secret})
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == "Пароль и PIN суперадминистратора меняет только суперадминистратор."
    assert _signed_in("admin").put(f"/api/auth/staff/{ADMIN_ID}", json={**card, "pin": "918273"}).status_code == 200


@pytest.mark.parametrize("secret", [{"password": "victor-password-2"}, {"pin": "918273"}])
def test_an_own_new_secret_given_in_the_directory_keeps_the_admin_mode_until_its_time(pin_api, secret):
    """«Сотрудники» is open by that mode: without it the screen would close on the person in the middle of the work."""
    _, clock = pin_api
    victor = _signed_in("victor")
    assert victor.post("/api/auth/admin-mode", json={"on": True}).json()["admin_mode"] is True
    card = {"name": "Victor", "department": "Цех", "role": "pm", "site": "", "active": True}
    saved = victor.put(f"/api/auth/staff/{VICTOR_ID}", json={**card, **secret})
    assert saved.status_code == 200, saved.text
    assert victor.get("/api/auth/me").json()["admin_mode"] is True and victor.get("/api/auth/staff").status_code == 200
    clock["now"] = NOW + timedelta(hours=6, minutes=1)
    assert victor.get("/api/auth/me").json()["admin_mode"] is False


def test_an_own_password_change_starts_a_fresh_session_without_the_admin_mode(pin_api):
    """Walk 08.12 (ADMIN-07): the session that changed the password goes on under a new cookie, but «Режим админа» is
    not carried over — `/me` says it is off at once, so the screen does not show a mode the server no longer grants."""
    victor = _signed_in("victor")
    assert victor.post("/api/auth/admin-mode", json={"on": True}).json()["admin_mode"] is True
    changed = victor.post("/api/auth/password", json={"current": "victor-password", "new": "victor-password-2"})
    assert changed.status_code == 200, changed.text
    victor.headers["X-CSRF-Token"] = victor.cookies.get("erp_csrf")
    me = victor.get("/api/auth/me").json()
    assert me["admin_mode"] is False and me["roles"] == ["commercial"]
    assert victor.get("/api/auth/staff").status_code == 403
