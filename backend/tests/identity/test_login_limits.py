"""Ограничение попыток входа (identity/login_limits.py): пауза растёт с каждой неверной попыткой и кончается блокировкой,
у PIN и пароля счёт свой; чужие попытки не закрывают вход на устройстве, где сотрудник уже входил; общий адрес прокси —
не один клиент; администратор снимает блокировку."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from threading import Thread
from uuid import RFC_4122, UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import QueuePool, StaticPool

from app.main import app
from app.modules.identity import application, login_limits
from app.modules.identity.application import (
    BAD_LOGIN,
    PIN_BAD,
    AuthenticationError,
    AuthenticationRateLimited,
    login,
    login_with_pin,
)
from app.modules.identity.domain import IdentityUser, hash_password, hash_pin
from app.modules.identity.infrastructure import (
    IdentityLoginThrottleRow,
    IdentitySessionRow,
    SqlAlchemyIdentityRepository,
    SqlAlchemyIdentityUnitOfWork,
    provision_user,
    seed_level_matrix,
)
from app.modules.identity.login_limits import (
    CLIENT_FAIL_LIMIT,
    GLOBAL_ALERT_THRESHOLD,
    GUARDED_CLIENT_FAIL_LIMIT,
    LOCKOUT_AT,
    LOGIN_FAIL_LIMIT,
    PIN_DAY_ALERT,
    UNKNOWN_CLIENT,
    Places,
    client_key,
    span,
)
from app.modules.requests.api import shop_now
from app.shared.clock import SHOP_TZ, as_utc
from app.shared.persistence import AuditEventRow, OutboxMessageRow, create_schema

NOW = datetime(2026, 12, 22, 7, 0, tzinfo=UTC)
BOSS = UUID("60000000-0000-0000-0000-000000000001")
PETROV = UUID("60000000-0000-0000-0000-000000000002")
SMIRNOVA = UUID("60000000-0000-0000-0000-000000000003")
PINS = {PETROV: "739164", SMIRNOVA: "482057"}
PASSWORDS = {"boss": "boss-password", "petrov": "petrov-password", "smirnova": "smirnova-password"}
WRONG_PIN = "105382"
PROXY = "172.18.0.1"  # the proxy's own side of the container network: not the address of a client


def _user(user_id: UUID, login_name: str, name: str, level: str) -> IdentityUser:
    return IdentityUser(
        id=user_id, login=login_name, email=f"{login_name}@example.test", name=name, department="Цех", role="staff",
        site=None, active=True, access_level=level,
    )


class Shop:
    """The ERP with a clock: who tries what, from which browser and address."""

    def __init__(self, sessions):
        self.sessions = sessions
        self.now = NOW

    def uow(self) -> SqlAlchemyIdentityUnitOfWork:
        return SqlAlchemyIdentityUnitOfWork(self.sessions)

    def wait(self, **span_of_time) -> None:
        self.now += timedelta(**span_of_time)

    def browser(self, address: str = PROXY) -> TestClient:
        return TestClient(app, client=(address, 50000))

    @staticmethod
    def _csrf(browser: TestClient) -> dict[str, str]:
        """The page sends it with every write, a sign-in over someone's open session included."""
        return {"X-CSRF-Token": browser.cookies.get("erp_csrf") or ""}

    def pin(self, browser: TestClient, who: UUID | str, pin: str | None = None):
        body = {"who": str(who), "pin": pin or PINS[who]}
        return browser.post("/api/auth/pin-login", json=body, headers=self._csrf(browser))

    def password(self, browser: TestClient, who: str, password: str | None = None):
        body = {"login": who, "password": password or PASSWORDS[who]}
        return browser.post("/api/auth/login", json=body, headers=self._csrf(browser))

    def signed_in(self, who: str = "boss", browser: TestClient | None = None) -> TestClient:
        browser = browser or self.browser()
        answer = self.password(browser, who)
        assert answer.status_code == 200, answer.text
        browser.headers["X-CSRF-Token"] = browser.cookies.get("erp_csrf")
        return browser

    def used_by(self, who: UUID, browser: TestClient | None = None) -> TestClient:
        """A browser the employee signed in on by PIN and signed out of."""
        browser = browser or self.browser()
        assert self.pin(browser, who).status_code == 200
        out = browser.post("/api/auth/logout", headers=self._csrf(browser))
        assert out.status_code == 204 and browser.get("/api/auth/me").status_code == 401
        return browser

    def close_pin(self, who: UUID, browser: TestClient | None = None) -> None:
        for _ in range(LOGIN_FAIL_LIMIT):
            assert self.pin(browser or self.browser(), who, WRONG_PIN).status_code == 401

    def rows(self) -> dict[str, IdentityLoginThrottleRow]:
        with self.sessions() as session:
            return {row.key: row for row in session.scalars(select(IdentityLoginThrottleRow))}

    def events(self, event_type: str) -> list[AuditEventRow]:
        with self.sessions() as session:
            return list(session.scalars(
                select(AuditEventRow).where(AuditEventRow.event_type == event_type).order_by(AuditEventRow.occurred_at)
            ))

    def alerts(self) -> list[dict]:
        with self.sessions() as session:
            return [row.payload for row in session.scalars(select(OutboxMessageRow))]


def _provision(sessions) -> None:
    with sessions() as session:
        for user, pin in (
            (_user(BOSS, "boss", "Директор", "superadmin"), None),
            (_user(PETROV, "petrov", "Петров Иван", "operator"), PINS[PETROV]),
            (_user(SMIRNOVA, "smirnova", "Смирнова Елена", "operator"), PINS[SMIRNOVA]),
        ):
            provision_user(session, user, hash_password(PASSWORDS[user.login]), pin_hash=hash_pin(pin) if pin else None)
        seed_level_matrix(session)
        session.commit()


@pytest.fixture()
def shop():
    engine = create_engine(
        "sqlite+pysqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    _provision(sessions)
    shop = Shop(sessions)
    app.state.identity_uow_factory = shop.uow
    app.state.cookie_secure = False
    app.state.identity_clock = lambda: shop.now
    app.dependency_overrides[shop_now] = lambda: shop.now
    yield shop
    app.dependency_overrides.pop(shop_now, None)
    for name in ("identity_uow_factory", "cookie_secure", "identity_clock"):
        delattr(app.state, name)
    engine.dispose()


# ── The account: the pause grows, the lockout outlives the 10-minute window ────────────────────────────────────


@pytest.mark.parametrize(("secret", "lockout"), [("pin", 24 * 60), ("password", 60)])
def test_the_pause_grows_with_every_wrong_attempt_up_to_the_lockout(shop, secret, lockout):
    def attempt(right: bool):
        if secret == "pin":
            return shop.pin(shop.browser(), PETROV, None if right else WRONG_PIN)
        return shop.password(shop.browser(), "petrov", None if right else "wrong-password")

    for _ in range(LOGIN_FAIL_LIMIT - 1):  # typing mistakes: nothing happens
        assert attempt(False).status_code == 401
    # 5th … 9th, then the lockout — the 11th wrong attempt gets it again: the series is remembered longer than it lasts.
    for minutes in (1, 2, 5, 15, 30, lockout, lockout):
        assert attempt(False).status_code == 401
        refused = attempt(True)
        assert refused.status_code == 429 and refused.headers["Retry-After"] == str(minutes * 60)
        assert f"Попробуйте через {span(timedelta(minutes=minutes))}" in refused.json()["detail"]
        shop.wait(minutes=minutes, seconds=-1)
        assert attempt(True).status_code == 429
        shop.wait(seconds=1)
    assert attempt(True).status_code == 200  # the stated time has passed
    assert attempt(False).status_code == 401 and attempt(True).status_code == 200  # and the series is over


def test_the_refusals_say_what_to_do(shop):
    shop.close_pin(PETROV)
    assert shop.pin(shop.browser(), PETROV).json()["detail"] == (
        "Слишком много неверных PIN. Попробуйте через 1 мин или войдите по логину и паролю. "
        "Снять блокировку раньше может администратор."
    )
    for _ in range(LOGIN_FAIL_LIMIT):
        assert shop.password(shop.browser(), "smirnova", "wrong-password").json()["detail"] == BAD_LOGIN
    assert shop.password(shop.browser(), "smirnova").json()["detail"] == (
        "Слишком много неверных попыток входа. Попробуйте через 1 мин. Снять блокировку раньше может администратор."
    )


@pytest.mark.parametrize(("left", "text"), [
    (timedelta(seconds=1), "1 мин"), (timedelta(minutes=4, seconds=1), "5 мин"), (timedelta(minutes=60), "1 ч"),
    (timedelta(minutes=61), "2 ч"), (timedelta(hours=24), "24 ч"),
])
def test_the_wait_is_never_promised_shorter_than_it_is(left, text):
    assert span(left) == text


def test_a_wrong_pin_never_closes_the_password_and_the_other_way_round(shop):
    shop.close_pin(PETROV)
    assert shop.password(shop.browser(), "petrov").status_code == 200
    for _ in range(LOGIN_FAIL_LIMIT):
        shop.password(shop.browser(), "smirnova", "wrong-password")
    assert shop.password(shop.browser(), "smirnova").status_code == 429
    assert shop.pin(shop.browser(), SMIRNOVA).status_code == 200


def test_the_login_and_the_email_are_one_account(shop):
    for typed in ("petrov", "Petrov@Example.test", " PETROV ", "petrov@example.test", "petrov"):
        assert shop.password(shop.browser(), typed, "wrong-password").status_code == 401
    assert shop.password(shop.browser(), "petrov@example.test", PASSWORDS["petrov"]).status_code == 429
    assert shop.password(shop.browser(), "petrov").status_code == 429


def test_a_series_is_forgotten_in_time(shop):
    for _ in range(LOGIN_FAIL_LIMIT - 1):
        shop.pin(shop.browser(), PETROV, WRONG_PIN)
    shop.wait(days=7)
    assert shop.pin(shop.browser(), PETROV, WRONG_PIN).status_code == 401  # the first again, not the fifth
    assert shop.pin(shop.browser(), PETROV).status_code == 200


def test_a_pause_is_time_that_passes_not_what_the_clock_on_the_wall_shows(shop):
    """The night of 25 October the shop's clock goes back an hour: a day of lockout ends at eleven, not at noon."""
    with shop.sessions() as session:
        since = as_utc(datetime(2026, 10, 24, 12, 0, tzinfo=SHOP_TZ))
        session.add(IdentityLoginThrottleRow(key="pin:petrov", window_started_at=since, failures=LOCKOUT_AT))
        session.commit()
    shop.now = datetime(2026, 10, 25, 10, 59, tzinfo=SHOP_TZ)
    assert shop.pin(shop.browser(), PETROV).headers["Retry-After"] == "60"
    [lock] = login_limits.login_locks(shop.now, shop.uow()).accounts["petrov"]
    assert lock.until == datetime(2026, 10, 25, 11, 0, tzinfo=SHOP_TZ)
    shop.now = datetime(2026, 10, 25, 11, 0, tzinfo=SHOP_TZ)
    assert shop.pin(shop.browser(), PETROV).status_code == 200


def test_an_administrator_lifts_the_lockout(shop):
    shop.close_pin(PETROV)
    for minutes in (1, 2, 5, 15, 30):
        shop.wait(minutes=minutes)
        assert shop.pin(shop.browser(), PETROV, WRONG_PIN).status_code == 401
    assert shop.pin(shop.browser(), PETROV).headers["Retry-After"] == str(24 * 60 * 60)

    boss = shop.signed_in()
    [petrov] = [row for row in boss.get("/api/auth/staff").json()["users"] if row["login"] == "petrov"]
    until = (shop.now + timedelta(days=1)).isoformat()
    assert petrov["login_locked_until"] == until
    assert petrov["login_locks"] == [
        {"what": "PIN", "until": until, "sign_in": True, "new_devices": True, "devices": 0, "everywhere": False},
    ]
    assert boss.post(f"/api/auth/staff/{PETROV}/login-lock/release").json() == {
        "released": 1, "login_locked_until": None, "login_locks": [],
    }
    assert shop.pin(shop.browser(), PETROV).status_code == 200
    [released] = shop.events("identity.login_lock_released")
    assert (released.aggregate_id, released.actor_name) == (PETROV, "Директор")


@pytest.mark.parametrize("secret", ["pin", "password"])
def test_a_new_pin_or_password_is_not_closed_by_what_was_tried_on_the_old_one(shop, secret):
    shop.close_pin(PETROV)
    for _ in range(LOGIN_FAIL_LIMIT):
        shop.password(shop.browser(), "petrov", "wrong-password")
    new = "918273" if secret == "pin" else "a-new-password"
    saved = shop.signed_in().put(f"/api/auth/staff/{PETROV}", json={
        "name": "Петров Иван", "department": "Цех", "role": "staff", "active": True, secret: new,
    })
    assert saved.status_code == 200, saved.text
    by_pin = shop.pin(shop.browser(), PETROV, new if secret == "pin" else PINS[PETROV])
    by_password = shop.password(shop.browser(), "petrov", new if secret == "password" else PASSWORDS["petrov"])
    assert (by_pin.status_code, by_password.status_code) == ((200, 429) if secret == "pin" else (429, 200))


def test_the_journal_has_every_lockout_and_the_administrators_are_told_once(shop):
    for minutes in (0, 0, 0, 0, 0, 1, 2, 5, 15, 30, 24 * 60):
        shop.wait(minutes=minutes)
        assert shop.pin(shop.browser(), PETROV, WRONG_PIN).status_code == 401
        shop.pin(shop.browser(), PETROV, WRONG_PIN) if minutes else None  # refused attempts add nothing
    closures = shop.events("identity.login_rate_limited")
    assert [event.details["reason"] for event in closures] == [
        "5 неверных подряд, закрыто на 1 мин", "6 неверных подряд, закрыто на 2 мин",
        "7 неверных подряд, закрыто на 5 мин", "8 неверных подряд, закрыто на 15 мин",
        "9 неверных подряд, закрыто на 30 мин", "10 неверных подряд, закрыто на 24 ч",
        "11 неверных подряд, закрыто на 24 ч",
    ]
    assert all(
        event.aggregate_id == PETROV and event.details["login"] == "petrov" and event.details["method"] == "pin"
        and event.details["source"] == "новое устройство" for event in closures
    )
    [alert] = shop.alerts()
    assert alert["type"] == "security" and alert["recipient_audiences"] == "technologist"
    assert alert["body"].startswith("Петров Иван («petrov»): неверных попыток подряд — 10 (PIN, новое устройство). Закрыто на 24 ч.")
    assert "на устройстве, где он уже входил, он войдёт как обычно" in alert["body"]
    assert login_limits.LOCK_RELEASE_HINT in alert["body"]


def test_forty_wrong_pins_a_day_over_everybody_are_told_whatever_the_pace(shop):
    """Two or three mistakes an hour close nothing and never reach thirty in ten minutes; the day's count sees them."""
    for index in range(PIN_DAY_ALERT):
        assert shop.pin(shop.browser(), f"nobody{index}@example.test", WRONG_PIN).status_code == 401
        assert len(shop.alerts()) == (1 if index == PIN_DAY_ALERT - 1 else 0)
        shop.wait(minutes=25)
    [alert] = shop.alerts()
    assert alert["title"] == "Много неверных PIN за сутки" and ": 40 —" in alert["body"]


def test_wrong_attempts_that_go_on_for_hours_are_told_once_in_six(shop):
    told = []
    for _ in range(4):
        for index in range(login_limits.GLOBAL_ALERT_THRESHOLD + 1):
            shop.password(shop.browser(), f"nobody{index}", "wrong-password")
        told.append(len(shop.alerts()))
        shop.wait(hours=2, minutes=5)
    assert told == [1, 1, 1, 2]


# ── A browser an employee has signed in on ─────────────────────────────────────────────────────────────────────


def test_strangers_do_not_close_the_device_people_sign_in_on(shop):
    tsd = shop.used_by(PETROV)
    shop.close_pin(PETROV)
    shop.close_pin(SMIRNOVA)
    assert shop.pin(shop.browser(), PETROV).status_code == 429
    assert shop.pin(tsd, PETROV).status_code == 200
    # The device is known, not only the person: the next one signs in on it too.
    assert shop.pin(tsd, SMIRNOVA).status_code == 200


def test_a_new_device_becomes_known_by_anyones_sign_in(shop):
    shop.close_pin(PETROV)
    new_device = shop.browser()
    assert shop.pin(new_device, PETROV).status_code == 429
    shop.used_by(SMIRNOVA, new_device)
    assert shop.pin(new_device, PETROV).status_code == 200


def test_a_known_device_is_limited_by_the_same_table(shop):
    tsd = shop.used_by(PETROV)
    for _ in range(LOGIN_FAIL_LIMIT - 1):
        assert shop.pin(tsd, SMIRNOVA, WRONG_PIN).status_code == 401
    for minutes in (1, 2, 5, 15, 30, 24 * 60):
        assert shop.pin(tsd, SMIRNOVA, WRONG_PIN).status_code == 401
        assert shop.pin(tsd, SMIRNOVA).headers["Retry-After"] == str(minutes * 60)
        shop.wait(minutes=minutes) if minutes < 24 * 60 else None
    boss = shop.signed_in()
    [row] = [row for row in boss.get("/api/auth/staff").json()["users"] if row["login"] == "smirnova"]
    assert [(lock["what"], lock["sign_in"], lock["new_devices"]) for lock in row["login_locks"]] == [("PIN", True, False)]
    # Per browser and account: her own devices and the others on this one are not touched.
    assert shop.pin(shop.browser(), SMIRNOVA).status_code == 200
    assert shop.pin(tsd, PETROV).status_code == 200
    assert boss.post(f"/api/auth/staff/{SMIRNOVA}/login-lock/release").json()["released"] == 1
    shop.used_by(PETROV, tsd)
    assert shop.pin(tsd, SMIRNOVA).status_code == 200


def test_signing_in_again_as_oneself_does_not_start_the_count_for_another_anew(shop):
    first, second = shop.used_by(PETROV), shop.browser()
    for _ in range(LOGIN_FAIL_LIMIT - 1):
        assert shop.pin(first, SMIRNOVA, WRONG_PIN).status_code == 401
    shop.used_by(PETROV, first)
    shop.used_by(PETROV, second)  # nor does another browser of the same person
    assert shop.pin(second, SMIRNOVA, WRONG_PIN).status_code == 401
    assert shop.pin(first, SMIRNOVA).status_code == shop.pin(second, SMIRNOVA).status_code == 429


@pytest.mark.parametrize("change", [{"pin": "918273"}, {"password": "a-new-password"}, {"active": False}])
def test_a_new_pin_or_password_and_switching_off_end_the_known_device(shop, change):
    tsd = shop.used_by(PETROV)  # signed out before the change: that browser is forgotten all the same
    boss = shop.signed_in()
    card = {"name": "Петров Иван", "department": "Цех", "role": "staff", "active": True}
    assert boss.put(f"/api/auth/staff/{PETROV}", json={**card, **change}).status_code == 200
    assert boss.put(f"/api/auth/staff/{PETROV}", json=card).status_code == 200
    shop.close_pin(SMIRNOVA)
    assert shop.pin(tsd, SMIRNOVA).status_code == 429


@pytest.mark.parametrize(("signed_out", "days", "known"), [(True, 6, True), (True, 8, False), (False, 29, True), (False, 31, False)])
def test_a_device_is_known_for_a_week_after_signing_out_and_a_month_at_most(shop, signed_out, days, known):
    tsd = shop.browser()
    shop.used_by(PETROV, tsd) if signed_out else shop.pin(tsd, PETROV)
    shop.wait(days=days)
    shop.close_pin(SMIRNOVA)
    assert shop.pin(tsd, SMIRNOVA).status_code == (200 if known else 429)


def test_the_browser_keeps_a_random_value_of_which_the_session_holds_only_the_hash(shop):
    tsd = shop.browser()
    answer = shop.pin(tsd, PETROV)
    [cookie] = [value for value in answer.headers.get_list("set-cookie") if value.startswith("erp_browser=")]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Max-Age=2592000" in cookie
    value = tsd.cookies.get("erp_browser")
    assert len(value) == 43 and value not in (tsd.cookies.get("erp_session"), tsd.cookies.get("erp_csrf"))
    with shop.sessions() as session:
        [row] = session.scalars(select(IdentitySessionRow))
        assert value not in str(row.__dict__) and row.id == application.browser_session_id(value)
    # It opens nothing by itself.
    other = shop.browser()
    for name in ("erp_browser", "erp_session"):
        other.cookies.set(name, value)
        assert other.get("/api/auth/me").status_code == 401


def test_an_invented_browser_value_is_a_stranger(shop):
    shop.close_pin(PETROV)
    browser = shop.browser()
    for value in ("x" * 43, "", "я" * 10, "y" * 4000):
        browser.cookies.clear()
        assert browser.post(
            "/api/auth/pin-login", json={"who": str(PETROV), "pin": PINS[PETROV]},
            headers={"Cookie": f"erp_browser={value}".encode()},
        ).status_code == 429


# ── The address: only one client's own ─────────────────────────────────────────────────────────────────────────


def test_mistakes_from_a_shared_address_close_nothing_for_the_others_behind_it(shop):
    """Behind the proxy many visitors have one address."""
    visitor = shop.browser(PROXY)
    for index in range(CLIENT_FAIL_LIMIT + 10):
        assert shop.password(visitor, f"nobody{index}", "wrong-password").status_code == 401
    assert shop.password(visitor, "petrov").status_code == 200
    assert shop.pin(shop.browser(PROXY), SMIRNOVA).status_code == 200
    assert shop.signed_in().get("/api/auth/staff").json()["locked_devices"] == 0
    assert not [key for key in shop.rows() if key.startswith("client:")]


@pytest.mark.parametrize("address", ["203.0.113.7", "192.168.1.20", "2001:db8:1:2::7"])
def test_an_address_of_one_client_still_closes_alone(shop, address):
    clumsy = shop.browser(address)
    for index in range(CLIENT_FAIL_LIMIT):
        assert shop.password(clumsy, f"nobody{index}", "wrong-password").status_code == 401
    refused = shop.password(clumsy, "petrov")
    assert refused.status_code == 429 and refused.json()["detail"] == (
        "С этого адреса слишком много неверных попыток входа. Попробуйте через 10 мин или войдите с другого устройства. "
        "Снять блокировку раньше может администратор."
    )
    assert shop.password(shop.browser("192.168.1.21"), "petrov").status_code == 200
    assert shop.signed_in().get("/api/auth/staff").json()["locked_devices"] == 1
    shop.wait(minutes=10)
    assert shop.password(clumsy, "petrov").status_code == 200


def test_wrong_pins_count_for_the_address_too(shop):
    clumsy = shop.browser("192.168.1.20")
    for _ in range(CLIENT_FAIL_LIMIT):
        assert shop.pin(clumsy, uuid4(), WRONG_PIN).status_code == 401
    for refused in (shop.pin(clumsy, PETROV), shop.password(clumsy, "petrov")):
        assert refused.status_code == 429 and refused.json()["detail"].startswith("С этого адреса")
    assert shop.pin(shop.browser("192.168.1.21"), PETROV).status_code == 200


def test_the_lowered_limit_of_an_address_is_for_new_browsers_only(shop):
    """The shop shares an address: strangers' mistakes made from it stop neither its own devices nor those signed in."""
    address = "192.168.1.20"
    tsd, petrov = shop.used_by(SMIRNOVA, shop.browser(address)), shop.signed_in("petrov", shop.browser(address))
    for index in range(GLOBAL_ALERT_THRESHOLD - GUARDED_CLIENT_FAIL_LIMIT):
        shop.password(shop.browser(), f"elsewhere{index}", "wrong-password")
    for index in range(GUARDED_CLIENT_FAIL_LIMIT):
        assert shop.password(shop.browser(address), f"nobody{index}", "wrong-password").status_code == 401
    assert shop.pin(shop.browser(address), PETROV).status_code == 429
    assert shop.pin(tsd, PETROV).status_code == 200
    own = {"current": PASSWORDS["petrov"], "pin": "204816"}
    assert petrov.post("/api/auth/approval-pin", json=own).status_code == 200
    # Theirs is the usual limit, not none.
    for index in range(CLIENT_FAIL_LIMIT - GUARDED_CLIENT_FAIL_LIMIT):
        shop.password(tsd, f"other{index}", "wrong-password")
    assert shop.pin(tsd, SMIRNOVA).status_code == 429


@pytest.mark.parametrize("host", [
    None, "", "testclient", "unknown", "127.0.0.1", "::1", "0.0.0.0", "169.254.1.1", "fe80::1", "172.16.0.1", "172.18.0.1",
    "172.31.255.254", "::ffff:172.18.0.1", "fd00:dead::1",
])
def test_these_are_not_the_address_of_one_client(host):
    assert client_key(host) == UNKNOWN_CLIENT


def test_these_are_and_each_counts_for_itself():
    hosts = ["192.168.1.20", "192.168.1.21", "10.0.0.5", "100.64.0.9", "172.15.0.1", "172.32.0.1", "203.0.113.7", "2001:db8:1:2::7"]
    keys = {client_key(host) for host in hosts}
    assert len(keys) == len(hosts) and UNKNOWN_CLIENT not in keys
    assert client_key("::ffff:192.168.1.20") == client_key("192.168.1.20")
    # One subscriber has a whole /64: another address of it is not another client.
    assert client_key("2001:db8:1:2:ffff::1") == client_key("2001:db8:1:2::7") != client_key("2001:db8:1:3::7")


# ── Logins nobody has ──────────────────────────────────────────────────────────────────────────────────────────


def test_an_unknown_login_is_answered_and_closed_exactly_like_a_real_one(shop):
    def answers(attempt) -> list[tuple[int, str, str | None]]:
        said = [attempt() for _ in range(LOGIN_FAIL_LIMIT + 1)]
        return [(answer.status_code, answer.json()["detail"], answer.headers.get("Retry-After")) for answer in said]

    assert answers(lambda: shop.password(shop.browser(), "petrov", "wrong-password")) \
        == answers(lambda: shop.password(shop.browser(), "nobody", "wrong-password"))
    unknown = UUID("60000000-0000-0000-0000-00000000dead")
    assert answers(lambda: shop.pin(shop.browser(), PETROV, WRONG_PIN)) \
        == answers(lambda: shop.pin(shop.browser(), unknown, WRONG_PIN)) \
        == answers(lambda: shop.pin(shop.browser(), "nobody@example.test", WRONG_PIN)) \
        == [(401, PIN_BAD, None)] * LOGIN_FAIL_LIMIT + [(429, shop.pin(shop.browser(), PETROV).json()["detail"], "60")]
    # What was typed is kept as a hash, here and in the journal: people type a password into the login field.
    assert not [key for key in shop.rows() if "nobody" in key.partition(":")[2]]
    failed = shop.events("identity.login_failed")
    assert not [event for event in failed if "nobody" in str(event.details)]
    assert {event.details.get("login") for event in failed} == {"petrov", None}


def test_unknown_logins_stop_filling_the_database_and_are_answered_as_before(shop, monkeypatch):
    monkeypatch.setattr(login_limits, "UNKNOWN_LOGINS_KEPT", 3)

    def kept() -> set[str]:
        return {key for key in shop.rows() if key.startswith("nobody:")}

    for index in range(8):
        shop.wait(seconds=1)
        assert shop.password(shop.browser(), f"nobody{index}", "wrong-password").json()["detail"] == BAD_LOGIN
        if index == 4:
            before = kept()
    assert len(before) == len(kept()) == 3 and not before & kept()  # the oldest give way to the new ones
    assert len(shop.events("identity.login_failed")) == 3
    assert shop.rows()["global:login"].failures == 8  # the overall count sees them all
    # One more closes in its turn, as a real one does.
    said = [shop.password(shop.browser(), "one-more", "wrong-password").status_code for _ in range(LOGIN_FAIL_LIMIT + 1)]
    assert said == [401] * LOGIN_FAIL_LIMIT + [429] and len(kept()) == 3
    assert len(shop.events("identity.login_failed")) == 3 + LOGIN_FAIL_LIMIT - 1  # all but the first, which needed room
    # An employee's own mistakes are counted and journalled as ever.
    journalled = len(shop.events("identity.login_failed"))
    assert shop.password(shop.browser(), "petrov", "wrong-password").status_code == 401
    assert shop.rows()["login:petrov"].failures == 1 and len(shop.events("identity.login_failed")) == journalled + 1


def test_locked_employees_are_people_not_counters_and_not_unknown_logins(shop):
    """«Сегодня» counts them («Снять блокировки входа»), «Сотрудники» shows what is closed for each."""
    for _ in range(LOGIN_FAIL_LIMIT):
        shop.password(shop.browser(), "nobody", "wrong-password")
        shop.password(shop.browser(), "petrov", "wrong-password")
    shop.close_pin(PETROV)
    locks = login_limits.login_locks(shop.now, shop.uow())
    assert list(locks.accounts) == ["petrov"]
    assert {(lock.what, lock.everywhere) for lock in locks.accounts["petrov"]} == {("пароль", True), ("PIN", True)}


def test_closed_everywhere_is_said_only_while_no_device_is_left(shop):
    def pin_locks() -> list[tuple]:
        closed = login_limits.login_locks(shop.now, shop.uow()).accounts.get("petrov", [])
        assert {lock.what for lock in closed} <= {"PIN"} and all(lock.sign_in for lock in closed)
        return [(lock.new_devices, lock.devices, lock.everywhere, (lock.until - shop.now).total_seconds() // 60) for lock in closed]

    shop.close_pin(PETROV)
    assert pin_locks() == [(False, 0, True, 1)]  # nobody has signed in on any device yet
    tsd, office = shop.browser(), shop.browser()
    shop.used_by(SMIRNOVA, tsd)
    assert pin_locks() == [(True, 0, False, 1)]  # there is one
    shop.used_by(SMIRNOVA, office)
    shop.close_pin(PETROV, tsd)
    assert pin_locks() == [(False, 0, True, 1)]  # what is closed where Smirnova was last is closed on both of hers
    shop.wait(minutes=1)
    assert pin_locks() == []
    assert shop.pin(tsd, PETROV, WRONG_PIN).status_code == 401  # the sixth there: two minutes
    assert pin_locks() == [(False, 2, False, 2)]
    shop.signed_in("petrov", tsd)  # by password: his own device from now on, and no PIN was tried on it
    assert pin_locks() == [(False, 1, False, 2)]
    for _ in range(6):
        shop.pin(shop.browser(), PETROV, WRONG_PIN)
        shop.wait(seconds=1)
    assert [lock[:3] for lock in pin_locks()] == [(True, 0, False), (False, 1, False)]


def test_a_browser_is_one_device_however_often_people_sign_in_on_it(shop):
    tsd = shop.used_by(PETROV)
    left_open = shop.browser()
    assert shop.pin(left_open, SMIRNOVA).status_code == 200
    before = left_open.cookies.get("erp_session")
    for who in (SMIRNOVA, PETROV, PETROV):
        shop.used_by(who, tsd)
        assert shop.pin(left_open, who).status_code == 200
    with shop.uow() as uow:
        assert uow.identity.known_browsers(shop.now, shop.now - timedelta(days=7)) == {str(PETROV): 2}
    old_cookie = shop.browser()
    old_cookie.cookies.set("erp_session", before)
    assert old_cookie.get("/api/auth/me").status_code == 401  # replaced in that browser: nobody's session any more
    assert left_open.get("/api/auth/me").status_code == 200


def test_a_session_opened_before_browsers_were_known_is_no_device(shop):
    shop.used_by(PETROV)
    with shop.sessions() as session:
        [row] = session.scalars(select(IdentitySessionRow))
        assert (row.id.version, row.id.variant) == (8, RFC_4122)
        session.add(IdentitySessionRow(
            id=uuid4(), user_id=SMIRNOVA, token_hash="t" * 64, csrf_hash="c" * 64, created_at=shop.now, last_seen_at=shop.now,
            expires_at=shop.now + timedelta(days=14), absolute_expires_at=shop.now + timedelta(days=30),
        ))
        session.commit()
    with shop.uow() as uow:
        assert uow.identity.known_browsers(shop.now, shop.now - timedelta(days=7)) == {str(PETROV): 1}


def test_a_pin_that_does_not_sign_an_administrator_in_is_not_shown_as_closed(shop):
    shop.close_pin(BOSS)
    boss = shop.signed_in()
    assert "boss" in login_limits.login_locks(shop.now, shop.uow()).accounts
    [row] = [row for row in boss.get("/api/auth/staff").json()["users"] if row["login"] == "boss"]
    assert row["login_locks"] == [] and row["login_locked_until"] is None


def test_what_is_closed_beside_the_sign_in_is_told_apart(shop):
    petrov = shop.signed_in("petrov")
    for _ in range(LOGIN_FAIL_LIMIT):
        petrov.post("/api/auth/password", json={"current": "wrong-password", "new": "another-password"})
    boss = shop.signed_in()

    def row() -> dict:
        return next(user for user in boss.get("/api/auth/staff").json()["users"] if user["login"] == "petrov")

    [lock] = row()["login_locks"]
    assert (lock["what"], lock["sign_in"], lock["new_devices"]) == ("подтверждение паролем или PIN", False, False)
    assert row()["login_locked_until"] is None and shop.pin(shop.browser(), PETROV).status_code == 200
    shop.close_pin(PETROV)
    assert [lock["sign_in"] for lock in row()["login_locks"]] == [False, True]
    assert row()["login_locked_until"] == (shop.now + timedelta(minutes=1)).isoformat()


# ── Many attempts at once, a secret changed meanwhile ──────────────────────────────────────────────────────────


def _during_the_check(monkeypatch, action) -> None:
    """Runs `action` once while a secret is being checked — what another request may do in the meantime."""
    real, pending = application.verify_password, [action]

    def check(secret: str, encoded: str) -> bool:
        if pending:
            pending.pop()()
        return real(secret, encoded)

    monkeypatch.setattr(application, "verify_password", check)


def test_a_right_pin_among_attempts_sent_at_once_does_not_pass_the_limit(shop, monkeypatch):
    def others() -> None:
        for _ in range(LOGIN_FAIL_LIMIT):
            with pytest.raises(AuthenticationError):
                login_with_pin(str(PETROV), WRONG_PIN, shop.now, shop.uow(), client_key=UNKNOWN_CLIENT)

    _during_the_check(monkeypatch, others)
    with pytest.raises(AuthenticationRateLimited):
        login_with_pin(str(PETROV), PINS[PETROV], shop.now, shop.uow(), client_key=UNKNOWN_CLIENT)
    with shop.sessions() as session:
        assert session.scalar(select(func.count()).select_from(IdentitySessionRow)) == 0


@pytest.mark.parametrize("busy", ["the process", "the account"])
def test_an_attempt_among_too_many_is_asked_to_repeat_and_is_not_counted(shop, monkeypatch, busy):
    if busy == "the process":
        monkeypatch.setattr(login_limits, "NEW_BROWSERS", Places(at_work=1, waiting=0))
        monkeypatch.setattr(login_limits, "KNOWN_BROWSERS", None)  # not theirs to take
        taken = login_limits.sign_in_place(known=False)
        taken.__enter__()  # and stays so to the end of the test
    else:
        def its_turn_does_not_come(_repository, _keys) -> None:
            raise login_limits.SignInBusy

        monkeypatch.setattr(SqlAlchemyIdentityRepository, "lock_throttle_keys", its_turn_does_not_come)
    for answer in (shop.pin(shop.browser(), PETROV), shop.password(shop.browser(), "petrov", "wrong-password")):
        assert answer.status_code == 503 and answer.headers["Retry-After"] == "3"
        assert answer.json()["detail"] == "Сейчас слишком много попыток входа. Повторите через несколько секунд."
    assert shop.rows() == {}


def test_a_process_works_on_a_few_sign_ins_at_once_and_takes_new_ones_when_they_end(shop, monkeypatch):
    """While each is being checked one more comes, so they pile up."""
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", Places(at_work=3, waiting=0))
    real, said, piled = application.verify_password, [], []

    def check(secret: str, encoded: str) -> bool:
        if len(piled) < 3:  # the last of these finds no place
            piled.append(secret)
            said.append(shop.password(shop.browser(), f"nobody{len(piled)}", "wrong-password").status_code)
        return real(secret, encoded)

    monkeypatch.setattr(application, "verify_password", check)
    # Right, wrong and refused, every one gives its place back: the second pile is like the first.
    for attempt in (lambda: shop.password(shop.browser(), "petrov"), lambda: shop.pin(shop.browser(), PETROV)):
        assert attempt().status_code == 200
        assert said == [503, 401, 401]
        said.clear()
        piled.clear()


def test_an_attempt_waits_a_moment_for_a_place(shop, monkeypatch):
    places = Places(at_work=1, waiting=1)
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", places)
    answers = []
    waiting = Thread(target=lambda: answers.append(shop.pin(shop.browser(), PETROV).status_code))
    with places.one():
        waiting.start()
        waiting.join(0.3)
        assert waiting.is_alive() and answers == []
        # There is no room for a second one to wait: it is told at once.
        assert shop.pin(shop.browser(), SMIRNOVA).status_code == 503
    waiting.join(20)
    assert answers == [200]
    monkeypatch.setattr(login_limits, "PLACE_WAIT", 0.05)
    with places.one():
        assert shop.pin(shop.browser(), SMIRNOVA).status_code == 503
    assert shop.pin(shop.browser(), SMIRNOVA).status_code == 200


def test_a_known_device_does_not_stand_behind_strangers(shop, monkeypatch):
    """Strangers have taken all they can, those who wait included."""
    tsd, counter = shop.used_by(PETROV), shop.used_by(SMIRNOVA)
    monkeypatch.setattr(login_limits, "NEW_BROWSERS", Places(at_work=1, waiting=0))
    with login_limits.sign_in_place(known=False):
        assert shop.pin(shop.browser(), SMIRNOVA).status_code == 503
        assert shop.pin(tsd, SMIRNOVA).status_code == shop.password(counter, "petrov").status_code == 200
        # An invented value is a stranger's, and a real one is good for as long as the device is known.
        stranger = shop.browser()
        stranger.cookies.set("erp_browser", "x" * 43)
        assert shop.pin(stranger, SMIRNOVA).status_code == 503
        shop.wait(days=31)
        assert shop.pin(tsd, SMIRNOVA).status_code == 503


@pytest.mark.parametrize(("secret", "change"), [
    ("pin", "pin"), ("pin", "level"), ("pin", "off"), ("password", "password"), ("password", "off"),
])
def test_a_sign_in_that_overlaps_the_administrators_change_does_not_open(shop, monkeypatch, secret, change):
    def administrator() -> None:
        with shop.uow() as uow:
            user = uow.identity.user_for_update(PETROV)
            if change == "pin":
                uow.identity.set_pin(PETROV, hash_pin("918273"))
            elif change == "password":
                uow.identity.set_password(PETROV, hash_password("a-new-password"))
            else:
                uow.identity.update_user(application.replace(user, **(
                    {"access_level": "superadmin"} if change == "level" else {"active": False}
                )))
            uow.identity.revoke_user_sessions(PETROV, shop.now)
            uow.commit()

    _during_the_check(monkeypatch, administrator)
    with pytest.raises(AuthenticationError, match="Неверный сотрудник или PIN|Неверный логин или пароль"):
        if secret == "pin":
            login_with_pin(str(PETROV), PINS[PETROV], shop.now, shop.uow(), client_key=UNKNOWN_CLIENT)
        else:
            login("petrov", PASSWORDS["petrov"], shop.now, shop.uow(), client_key=UNKNOWN_CLIENT)
    with shop.sessions() as session:
        assert session.scalar(select(func.count()).select_from(IdentitySessionRow)) == 0


def test_no_database_connection_is_held_while_the_secret_is_checked(tmp_path, monkeypatch):
    """The check is slow on purpose: meanwhile the connection serves others."""
    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'one.db').as_posix()}", connect_args={"check_same_thread": False},
        poolclass=QueuePool, pool_size=1, max_overflow=0, pool_timeout=0.2,
    )
    create_schema(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    _provision(sessions)
    free: list[int] = []

    def someone_else() -> None:
        with sessions() as session:  # the only connection of the pool
            free.append(session.scalar(select(func.count()).select_from(IdentitySessionRow)))

    try:
        for secret, attempt in (
            ("password", lambda: login("petrov", PASSWORDS["petrov"], NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")),
            ("pin", lambda: login_with_pin(str(PETROV), PINS[PETROV], NOW, SqlAlchemyIdentityUnitOfWork(sessions), client_key="t")),
        ):
            with monkeypatch.context() as patch:
                _during_the_check(patch, someone_else)
                assert attempt().principal.actor.id == PETROV, secret
        assert free == [0, 1]
    finally:
        engine.dispose()


# ── Counters written by the version before ─────────────────────────────────────────────────────────────────────


def test_rows_of_the_version_before_are_read_and_close_nobody_for_good(shop):
    from app.modules.identity.domain import secret_hash

    with shop.sessions() as session:
        started = (shop.now - timedelta(minutes=5)).replace(tzinfo=None)
        for key, failures in (("login:petrov", 10), (f"client:{secret_hash(PROXY)}", 30), ("global:login", 40)):
            session.add(IdentityLoginThrottleRow(key=key, window_started_at=started, failures=failures))
        session.commit()
    # The proxy's address was closed for everybody: it is not looked at any more.
    assert shop.password(shop.browser(), "smirnova").status_code == 200
    refused = shop.password(shop.browser(), "petrov")
    assert refused.status_code == 429 and refused.headers["Retry-After"] == str(55 * 60)
    assert shop.pin(shop.browser(), PETROV).status_code == 200  # the PIN had no counter of its own then
    shop.wait(minutes=55)
    assert shop.password(shop.browser(), "petrov").status_code == 200


# ── The secret typed again by someone signed in ────────────────────────────────────────────────────────────────


def test_the_own_password_form_counts_wrong_current_passwords(shop):
    petrov = shop.signed_in("petrov")
    form = {"current": "wrong-password", "new": "another-password"}
    for _ in range(LOGIN_FAIL_LIMIT):
        assert petrov.post("/api/auth/password", json=form).status_code == 422
    refused = petrov.post("/api/auth/password", json={**form, "current": PASSWORDS["petrov"]})
    assert refused.status_code == 429 and refused.headers["Retry-After"] == "60"
    assert shop.password(shop.browser(), "petrov").status_code == 200  # the sign-in itself is not closed by it
    shop.wait(minutes=1)
    assert petrov.post("/api/auth/password", json={**form, "current": PASSWORDS["petrov"]}).status_code == 200


def test_strangers_do_not_stop_an_employee_from_signing(shop):
    petrov = shop.signed_in("petrov")
    shop.close_pin(PETROV)
    for _ in range(LOGIN_FAIL_LIMIT):
        shop.password(shop.browser(), "petrov", "wrong-password")
    for current in (PINS[PETROV], PASSWORDS["petrov"]):
        approval = {"current": current, "pin": "604816" if current.isdigit() else "204816"}
        made = petrov.post("/api/auth/approval-pin", json=approval)
        assert made.status_code == 200, made.text
