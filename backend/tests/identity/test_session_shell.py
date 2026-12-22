"""The application frame and identity (walk 08.12, SHELL-04/17/18, ADMIN-07/08): the screen names the person it shows,
the public PIN list carries names only, the administrator lifts a sign-in lock from «Сотрудники», and an own password
change ends the employee's other sessions."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.modules.identity.application import LOCK_RELEASE_HINT, LOGIN_FAIL_LIMIT
from app.modules.identity.domain import IdentityUser, hash_password
from app.modules.identity.infrastructure import provision_user
from app.shared.persistence import AuditEventRow, OutboxMessageRow
from tests.identity.test_access import ADMIN_ID, BUYER_ID, RECEIVER_ID, _client, access_api  # noqa: F401  (fixture)


def _events(sessions, event_type: str) -> list[AuditEventRow]:
    with sessions() as session:
        return list(session.scalars(select(AuditEventRow).where(AuditEventRow.event_type == event_type)))


def _lock(login: str) -> None:
    robot = TestClient(app, client=("198.51.100.7", 50000))
    for _ in range(LOGIN_FAIL_LIMIT):
        assert robot.post("/api/auth/login", json={"login": login, "password": "wrong-password"}).status_code == 401


# ── SHELL-04: two tabs, one cookie ─────────────────────────────────────────────────────────────────


def test_a_request_for_another_person_is_refused_before_any_route(access_api):  # noqa: F811
    buyer = _client("buyer", "buyer-password")
    assert buyer.get("/api/auth/profile", headers={"X-ERP-User": str(BUYER_ID)}).status_code == 200
    # The tab still shows the administrator, the cookie is the buyer's now: no read, no write under the wrong name.
    read = buyer.get("/api/auth/profile", headers={"X-ERP-User": str(ADMIN_ID)})
    write = buyer.post("/api/auth/password", json={"current": "buyer-password", "new": "another-password"},
                       headers={"X-ERP-User": str(ADMIN_ID)})
    assert read.status_code == 409 and read.json()["detail"]["code"] == "session_changed"
    assert write.status_code == 409
    assert _client("buyer", "buyer-password")  # the password did not change
    # «Who am I», sign-out and the requests without the header stay open: that is how the tab learns the new person.
    assert buyer.get("/api/auth/me", headers={"X-ERP-User": str(ADMIN_ID)}).json()["user"]["id"] == str(BUYER_ID)
    assert buyer.get("/api/auth/profile").status_code == 200


def test_without_a_session_the_header_changes_nothing(access_api):  # noqa: F811
    assert TestClient(app).get("/api/auth/profile", headers={"X-ERP-User": str(ADMIN_ID)}).status_code == 401


# ── SHELL-18: the open PIN list ─────────────────────────────────────────────────────────────────────


def test_login_list_names_namesakes_apart_without_departments(access_api):  # noqa: F811
    from uuid import UUID

    with access_api() as session:
        for index, site in enumerate(("ЦАР", "ЖУК", "ЖУК"), start=1):
            provision_user(session, IdentityUser(
                id=UUID(int=900 + index), login=f"smirnova{index}", email=f"smirnova{index}@example.test",
                name="Смирнова Елена", department="Склад", role="staff", site=site, active=True,
            ), hash_password("smirnova-password"))
        session.commit()
    staff = TestClient(app).get("/api/auth/login-staff").json()["staff"]
    namesakes = [row for row in staff if row["name"] == "Смирнова Елена"]
    assert [row["hint"] for row in namesakes] == ["ЦАР", "ЖУК · № 1", "ЖУК · № 2"]
    assert all("hint" not in row for row in staff if row["name"] != "Смирнова Елена")
    assert "Склад" not in str(staff) and "ИТ" not in str(staff)


def test_people_list_is_for_signed_in_screens(access_api):  # noqa: F811
    assert TestClient(app).get("/api/auth/people").status_code == 401
    people = _client("receiver", "recv-password").get("/api/auth/people").json()["staff"]
    assert {"id": str(BUYER_ID), "name": "Buyer", "department": "ИТ"} in people


# ── SHELL-17 / ADMIN-08: the sign-in lock on the «Сотрудники» screen ───────────────────────────────────


def test_staff_list_shows_the_lock_and_the_administrator_lifts_it(access_api):  # noqa: F811
    _lock("receiver")
    admin = _client("admin", "admin-password")
    users = {row["id"]: row for row in admin.get("/api/auth/staff").json()["users"]}
    assert users[str(RECEIVER_ID)]["login_locked_until"].startswith("2026-09-29T12:01")  # a minute from the 5th failure
    assert users[str(BUYER_ID)]["login_locked_until"] is None
    assert TestClient(app).post("/api/auth/login", json={"login": "receiver", "password": "recv-password"}).status_code == 429

    buyer = _client("buyer", "buyer-password")
    assert buyer.post(f"/api/auth/staff/{RECEIVER_ID}/login-lock/release").status_code == 403
    released = admin.post(f"/api/auth/staff/{RECEIVER_ID}/login-lock/release")
    assert released.status_code == 200 and released.json()["released"] == 1
    assert _client("receiver", "recv-password").get("/api/auth/me").status_code == 200
    assert all(row["login_locked_until"] is None for row in admin.get("/api/auth/staff").json()["users"])
    [event] = _events(access_api, "identity.login_lock_released")
    assert event.aggregate_id == RECEIVER_ID and event.actor_name == "Admin"
    assert event.details == {"login": "receiver", "name": "Receiver", "released": "1"}
    assert admin.post("/api/auth/staff/00000000-0000-0000-0000-00000000dead/login-lock/release").status_code == 404


def test_a_lock_taken_by_the_email_is_the_employees_too(access_api):  # noqa: F811
    _lock("receiver@example.test")
    admin = _client("admin", "admin-password")
    receiver = next(row for row in admin.get("/api/auth/staff").json()["users"] if row["id"] == str(RECEIVER_ID))
    assert receiver["login_locked_until"] is not None
    assert admin.post(f"/api/auth/staff/{RECEIVER_ID}/login-lock/release").json()["released"] == 1


def test_locked_devices_are_counted_for_release_all(access_api):  # noqa: F811
    robot = TestClient(app, client=("198.51.100.8", 50000))
    for index in range(30):
        robot.post("/api/auth/login", json={"login": f"nobody{index}", "password": "wrong-password"})
    admin = _client("admin", "admin-password")
    assert admin.get("/api/auth/staff").json()["locked_devices"] == 1
    assert admin.post("/api/auth/login-locks/release", json={}).status_code == 200
    assert admin.get("/api/auth/staff").json()["locked_devices"] == 0


def test_the_alert_sends_the_administrator_to_the_staff_screen(access_api):  # noqa: F811
    robot = TestClient(app, client=("198.51.100.8", 50000))
    for index in range(30):
        robot.post("/api/auth/login", json={"login": f"nobody{index}", "password": "wrong-password"})
    with access_api() as session:
        [alert] = session.scalars(select(OutboxMessageRow))
    assert LOCK_RELEASE_HINT in alert.payload["body"]
    assert "«Сотрудники»" in alert.payload["body"] and "release-login" not in alert.payload["body"]


# ── ADMIN-07: own password change ───────────────────────────────────────────────────────────────────


def test_own_password_change_ends_the_other_sessions_and_keeps_this_one(access_api):  # noqa: F811
    laptop = _client("buyer", "buyer-password")
    stolen = laptop.cookies.get("erp_session")
    phone = _client("buyer", "buyer-password")
    admin = _client("admin", "admin-password")
    done = laptop.post("/api/auth/password", json={"current": "buyer-password", "new": "another-password"})
    assert done.status_code == 200 and done.json() == {"closed_sessions": 1}
    # This browser goes on under a new cookie and CSRF secret; a copy of the old cookie is dead.
    assert laptop.cookies.get("erp_session") != stolen
    laptop.headers["X-CSRF-Token"] = laptop.cookies.get("erp_csrf")
    assert laptop.get("/api/auth/me").status_code == 200
    assert laptop.put("/api/auth/ui-settings/stock.grouped", json={"value": {}}).status_code == 200
    thief = TestClient(app)
    thief.cookies.set("erp_session", stolen)
    assert thief.get("/api/auth/me").status_code == 401
    assert phone.get("/api/auth/me").status_code == 401
    assert admin.get("/api/auth/me").status_code == 200  # someone else's session is untouched


def test_a_pin_lock_of_a_mixed_case_login_is_seen_and_lifted(access_api):  # noqa: F811
    from uuid import UUID

    from app.modules.identity.domain import hash_pin

    worker = UUID(int=777)
    with access_api() as session:
        provision_user(session, IdentityUser(
            id=worker, login="Ivanov.Master", email="ivanov@example.test", name="Иванов Павел", department="Цех",
            role="staff", site=None, active=True,
        ), hash_password("ivanov-password"), pin_hash=hash_pin("135790"))
        session.commit()
    robot = TestClient(app, client=("198.51.100.9", 50000))
    for _ in range(LOGIN_FAIL_LIMIT):
        assert robot.post("/api/auth/pin-login", json={"who": str(worker), "pin": "000000"}).status_code == 401
    assert robot.post("/api/auth/pin-login", json={"who": str(worker), "pin": "135790"}).status_code == 429
    admin = _client("admin", "admin-password")
    row = next(user for user in admin.get("/api/auth/staff").json()["users"] if user["id"] == str(worker))
    assert row["login_locked_until"] is not None
    assert admin.post(f"/api/auth/staff/{worker}/login-lock/release").json()["released"] == 1
    assert TestClient(app).post("/api/auth/pin-login", json={"who": str(worker), "pin": "135790"}).status_code == 200
