from datetime import datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app
from app.modules.identity.domain import AccessMode, IdentityUser, hash_password
from app.modules.identity.infrastructure import (
    SqlAlchemyIdentityUnitOfWork,
    provision_user,
    seed_level_matrix,
)
from app.modules.identity.middleware import cookie_setting
from app.modules.procurement.infrastructure import SqlAlchemyProcurementUnitOfWork
from app.modules.requests.api import moscow_now
from app.modules.requests.infrastructure import SqlAlchemyUnitOfWork
from app.shared.persistence import create_schema
from app.shared.clock import MOSCOW


NOW = datetime(2026, 9, 15, 10, 0)


@pytest.fixture()
def identity_api():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as session:
        provision_user(
            session,
            IdentityUser(
                id=UUID("10000000-0000-0000-0000-000000000001"),
                login="petrov",
                email="petrov@example.test",
                name="Петров",
                department="Закупки",
                role="buyer",
                site=None,
                active=True,
            ),
            hash_password("correct-password"),
            level_access={
                "requests": AccessMode.EDIT,
                "procurement": AccessMode.EDIT,
            },
        )
        seed_level_matrix(session)  # a migrated database: every matrix level has its explicit cells (0086)
        session.commit()
    app.state.identity_uow_factory = lambda: SqlAlchemyIdentityUnitOfWork(sessions)
    app.state.uow_factory = lambda: SqlAlchemyUnitOfWork(sessions)
    app.state.procurement_uow_factory = lambda: SqlAlchemyProcurementUnitOfWork(sessions)
    app.state.cookie_secure = False
    app.state.identity_clock = lambda: NOW
    app.dependency_overrides[moscow_now] = lambda: NOW
    yield TestClient(app)
    app.dependency_overrides.pop(moscow_now, None)
    for name in (
        "identity_uow_factory",
        "uow_factory",
        "procurement_uow_factory",
        "cookie_secure",
        "identity_clock",
    ):
        delattr(app.state, name)
    engine.dispose()


def request_payload() -> dict:
    return {
        "requests": [
            {
                "purpose": "RND",
                "delivery_point": "г. Москва, ул. 6-я Радиальная, д. 17",
                "name": "Разъём",
                "item_type": "Комплектующие",
                "quantity": str(Decimal("2")),
                "unit": "шт",
                "quality_document": "Нет",
                "procurement_deadline": "2026-09-18",
                "planned_date": "2026-09-25",
            }
        ]
    }


def test_login_cookie_resolves_principal_and_logout_revokes_it(identity_api):
    client = identity_api
    login = client.post(
        "/api/auth/login",
        json={"login": "petrov", "password": "correct-password"},
    )

    assert login.status_code == 200, login.text
    assert login.json()["user"]["id"] == "10000000-0000-0000-0000-000000000001"
    assert "session_token" not in login.json()
    assert "HttpOnly" in login.headers.get("set-cookie", "")
    assert client.get("/api/auth/me").status_code == 200

    csrf = client.cookies.get("erp_csrf")
    logout = client.post("/api/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_profile_carries_blank_personnel_fields_until_they_are_filled(identity_api):
    client = identity_api
    assert client.post("/api/auth/login", json={"login": "petrov", "password": "correct-password"}).status_code == 200

    profile = client.get("/api/auth/profile").json()

    assert profile["name"] == "Петров" and profile["department"] == "Закупки"
    assert {key: profile[key] for key in (
        "personnel_number", "job_title", "qualification", "job_since", "manager_id", "manager", "department_head",
    )} == {
        "personnel_number": "", "job_title": "", "qualification": "", "job_since": None, "manager_id": None,
        "manager": None, "department_head": None,
    }


def test_cookie_authenticated_write_requires_matching_csrf(identity_api):
    client = identity_api
    assert client.post(
        "/api/auth/login",
        json={"login": "petrov", "password": "correct-password"},
    ).status_code == 200

    denied = client.post(
        "/api/requests",
        headers={"Idempotency-Key": "csrf:denied"},
        json=request_payload(),
    )
    csrf = client.cookies.get("erp_csrf")
    allowed = client.post(
        "/api/requests",
        headers={"Idempotency-Key": "csrf:allowed", "X-CSRF-Token": csrf},
        json=request_payload(),
    )

    assert denied.status_code == 403
    assert allowed.status_code == 201, allowed.text


def test_login_error_is_generic(identity_api):
    response = identity_api.post(
        "/api/auth/login",
        json={"login": "unknown", "password": "wrong-password"},
    )

    assert response.status_code == 401
    assert response.json()["detail"] == (
        "Неверный логин или пароль. Проверьте раскладку и Caps Lock. Забыли пароль — обратитесь к администратору."
    )


def test_persisted_sqlite_session_accepts_aware_server_clock(identity_api):
    aware_now = datetime(2026, 9, 15, 10, 0, tzinfo=MOSCOW)
    app.state.identity_clock = lambda: aware_now
    app.dependency_overrides[moscow_now] = lambda: aware_now

    assert identity_api.post(
        "/api/auth/login",
        json={"login": "petrov", "password": "correct-password"},
    ).status_code == 200
    csrf = identity_api.cookies.get("erp_csrf")
    response = identity_api.post(
        "/api/requests",
        headers={"Idempotency-Key": "aware-clock", "X-CSRF-Token": csrf},
        json=request_payload(),
    )

    assert response.status_code == 201, response.text


def test_secure_mode_uses_host_only_cookie_prefixes(identity_api):
    app.state.cookie_secure = True

    response = identity_api.post(
        "/api/auth/login",
        json={"login": "petrov", "password": "correct-password"},
    )

    cookies = response.headers.get_list("set-cookie")
    assert any(cookie.startswith("__Host-erp_session=") for cookie in cookies)
    assert any(cookie.startswith("__Host-erp_csrf=") for cookie in cookies)
    assert all("Secure" in cookie for cookie in cookies)
    assert all("Domain=" not in cookie for cookie in cookies)


CREDENTIALS = {"login": "petrov", "password": "correct-password"}
COOKIES = ("erp_session", "erp_csrf", "erp_browser")


def _given(answer) -> dict[str, str]:
    """The cookies an answer sets (not the ones it deletes): name → the whole header."""
    headers = answer.headers.get_list("set-cookie")
    return {header.partition("=")[0]: header for header in headers if "Max-Age=2592000" in header}


def _over(browser: TestClient, scheme: str) -> TestClient:
    """The same browser at the same https name, as the ERP sees it: a proxy that passes the scheme on, or one that does
    not (`http`)."""
    browser.base_url = f"{scheme}://erp.example.test"
    return browser


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_the_shop_setting_gives_what_it_gave_whatever_scheme_the_proxy_passes(identity_api, scheme):
    """ERP_COOKIE_SECURE=0: one more proxy that passes https on changes neither the cookies nor HSTS by itself."""
    answer = _over(identity_api, scheme).post("/api/auth/login", json=CREDENTIALS)
    assert list(_given(answer)) == list(COOKIES)
    assert not any("Secure" in header for header in answer.headers.get_list("set-cookie"))
    assert "strict-transport-security" not in answer.headers


def test_by_address_https_gets_secure_cookies_and_the_shop_ip_plain_ones(identity_api):
    app.state.cookie_secure = "auto"
    plain = _given(TestClient(app).post("/api/auth/login", json=CREDENTIALS))
    secure = _given(_over(TestClient(app), "https").post("/api/auth/login", json=CREDENTIALS))
    assert list(plain) == list(COOKIES) and not any("Secure" in header for header in plain.values())
    assert list(secure) == [f"__Host-{name}" for name in COOKIES]
    assert all("; Secure" in header and "SameSite=strict" in header for header in secure.values())


def test_by_address_a_browser_goes_between_two_ways_to_one_name_without_signing_in_again(identity_api):
    """One name, two ways: straight in the shop (https reaches the ERP) and through the public entrance (reads http)."""
    write = {"url": "/api/auth/ui-settings/stock.grouped", "json": {"value": {}}}
    browser = _over(TestClient(app), "http")
    assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 200  # before the setting
    app.state.cookie_secure = "auto"
    csrf = {"X-CSRF-Token": browser.cookies.get("erp_csrf")}
    for scheme in ("https", "http"):
        assert _over(browser, scheme).get("/api/auth/me").status_code == 200
        assert browser.put(**write).status_code == 403 and browser.put(**write, headers=csrf).status_code == 200

    # The next sign-in leaves one set of cookies in the browser: the secure one, good both ways.
    assert _over(browser, "https").post("/api/auth/login", json=CREDENTIALS, headers=csrf).status_code == 200
    secure = sorted(f"__Host-{name}" for name in COOKIES)
    assert sorted(browser.cookies.keys()) == secure
    csrf = {"X-CSRF-Token": browser.cookies.get("__Host-erp_csrf")}
    jar = {"Cookie": "; ".join(f"{name}={value}" for name, value in browser.cookies.items())}  # sent: the browser is on https
    _over(browser, "http")
    assert browser.get("/api/auth/me", headers=jar).status_code == 200
    assert browser.put(**write, headers={**jar, **csrf}).status_code == 200
    again = browser.post("/api/auth/login", json=CREDENTIALS, headers={**jar, **csrf})
    assert sorted(_given(again)) == secure


def test_signing_out_leaves_only_the_browsers_own_cookie(identity_api):
    app.state.cookie_secure = "auto"
    browser = _over(TestClient(app), "https")
    assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 200
    csrf = {"X-CSRF-Token": browser.cookies.get("__Host-erp_csrf")}
    assert browser.post("/api/auth/logout", headers=csrf).status_code == 204
    assert list(browser.cookies.keys()) == ["__Host-erp_browser"] and browser.get("/api/auth/me").status_code == 401


def test_the_setting_turned_back_leaves_no_secure_cookies_behind(identity_api):
    """The page sends the CSRF secret of the `__Host-` cookie first: a stale one would refuse every write."""
    app.state.cookie_secure = "auto"
    browser = _over(TestClient(app), "https")
    browser.post("/api/auth/login", json=CREDENTIALS)
    app.state.cookie_secure = False
    assert browser.get("/api/auth/me").status_code == 401
    assert browser.post("/api/auth/login", json=CREDENTIALS).status_code == 200
    assert sorted(browser.cookies.keys()) == sorted(COOKIES)


def test_the_secure_setting_reads_no_plain_cookie(identity_api):
    assert identity_api.post("/api/auth/login", json=CREDENTIALS).status_code == 200
    app.state.cookie_secure = True
    assert identity_api.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(("value", "setting"), [
    ("1", True), ("", True), ("yes", True), ("0", False), (" No ", False), ("false", False), (" AUTO ", "auto"),
])
def test_the_cookie_setting(value, setting):
    assert cookie_setting(value) == setting


def test_duplicate_security_cookie_is_rejected(identity_api):
    client = identity_api
    assert client.post(
        "/api/auth/login",
        json={"login": "petrov", "password": "correct-password"},
    ).status_code == 200
    token = client.cookies.get("erp_session")

    response = client.get(
        "/api/auth/me",
        headers={"Cookie": f"erp_session={token}; erp_session=attacker"},
    )

    assert response.status_code == 401
