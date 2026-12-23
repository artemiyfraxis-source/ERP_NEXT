"""The agent's key: one short-lived command per named PC, who may re-key a known PC, the old and the current form of a
key, its term moved by the heartbeat, and the bench right of the VNA PC."""

import re
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.modules.identity import application as identity_application
from app.modules.identity.domain import IdentityUser, hash_password
from app.modules.identity.infrastructure import IdentityApiTokenRow, IdentityUserRow, provision_user
from app.modules.warehouse.devices import VnaBindingRow, VnaControlRow
from app.modules.warehouse.scan_agents import INSTALL_TTL, ScanAgentInstallRow, pc_key
from app.modules.warehouse.scan_jobs import VNA_CONTROL_SCOPE, AgentTokenRow
from app.shared.clock import as_utc
from app.workflows.scan_agent_install import AGENT_TOKEN_DAYS
from tests.identity.test_api_tokens import _bearer, _csrf, _issue, _login, tokens_api  # noqa: F401
from tests.workflows.test_vna_measurement_api import action, answer, capture, control_heartbeat, create, env, poll  # noqa: F401

BASE = "/api/stock/scan/agent"
BEAT, CLAIM = f"{BASE}/heartbeat", f"{BASE}/claim"


def _person(sessions, login: str, level: str) -> TestClient:
    with sessions() as session:
        provision_user(session, IdentityUser(
            id=uuid4(), login=login, email=f"{login}@example.test", name=login.title(), department="Склад",
            role="installer", site=None, active=True, access_level=level), hash_password(f"{login}-password"))
        session.commit()
    return _login(login)


def _command(person, pc="SKLAD-1", **wish) -> str:
    response = person.post(f"{BASE}/install-token", json={"pc_name": pc, **wish}, headers=_csrf(person))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()["command"]


def _secret(command: str) -> str:
    return re.search(r"-InstallToken '([^']+)'", command)[1]


def _enroll(secret: str, machine="m-1", pc="SKLAD-1", client=None):
    return (client or TestClient(app)).post(
        f"{BASE}/enroll", json={"install_token": secret, "machine_id": machine, "pc_name": pc})


def _install(person, machine="m-1", pc="SKLAD-1", **wish) -> dict:
    response = _enroll(_secret(_command(person, pc, **wish)), machine, pc)
    assert response.status_code == 200, response.text
    return _bearer(response.json()["token"])


def _beat(key, machine="m-1", pc="SKLAD-1"):
    return TestClient(app).post(BEAT, json={"machine_id": machine, "pc_name": pc, "version": "2.16.0"}, headers=key)


def _pcs(admin) -> dict:
    response = admin.get(f"{BASE}/pcs")
    assert response.status_code == 200, response.text
    return {pc["pc"]: pc for pc in response.json()["pcs"]}


@pytest.fixture()
def bench_scope(monkeypatch):
    """The bench right as identity will list it (its line comes with the sign-in rules)."""
    monkeypatch.setitem(identity_application.API_TOKEN_SCOPES, VNA_CONTROL_SCOPE, "Управление ВАЦ (агент ПК стенда)")


# --- the command ----------------------------------------------------------------------------------------------------


def test_the_command_is_for_one_pc_once_and_for_minutes(tokens_api):  # noqa: F811
    sessions, clock = tokens_api
    admin = _login("admin")
    secret = _secret(_command(admin, "sklad-1"))
    with sessions() as session:
        row = session.query(ScanAgentInstallRow).one()
        assert as_utc(row.expires_at) - as_utc(row.created_at) == INSTALL_TTL <= timedelta(minutes=15)
        assert secret not in "".join(str(getattr(row, column.key)) for column in row.__table__.columns)
    other = _enroll(secret, pc="OFFICE-1")
    assert other.status_code == 403 and "другого ПК" in other.json()["detail"]
    assert _enroll(secret).status_code == 200, "the other PC did not spend it"
    assert _enroll(secret, machine="m-2").status_code == 403, "one-time"

    late = _secret(_command(admin, "SKLAD-2"))
    clock.now += INSTALL_TTL + timedelta(seconds=1)
    assert _enroll(late, "m-2", "SKLAD-2").status_code == 403


def test_the_minutes_are_counted_across_the_autumn_clock_change(tokens_api):  # noqa: F811
    _sessions, clock = tokens_api
    berlin = ZoneInfo("Europe/Berlin")
    start = datetime(2027, 10, 31, 0, 50, tzinfo=UTC)  # 02:50 of the hour that comes twice
    clock.now = start.astimezone(berlin)
    admin = _login("admin")
    early, late = _secret(_command(admin)), _secret(_command(admin))
    clock.now = (start + INSTALL_TTL - timedelta(minutes=1)).astimezone(berlin)
    assert _enroll(early).status_code == 200
    clock.now = (start + INSTALL_TTL + timedelta(minutes=1)).astimezone(berlin)
    assert _enroll(late).status_code == 403


@pytest.mark.parametrize("body", [None, {}, {"pc_name": ""}, {"pc_name": "два слова"}, {"pc_name": "a'; calc; '"}, {"pc_name": "x" * 64}])
def test_without_a_pc_name_no_command_is_made(tokens_api, body):  # noqa: F811
    sessions, _ = tokens_api
    admin = _login("admin")
    response = admin.post(f"{BASE}/install-token", json=body, headers=_csrf(admin))
    assert response.status_code == 422 and "имя ПК" in response.json()["detail"]
    with sessions() as session:
        assert session.query(ScanAgentInstallRow).count() == 0


def test_the_pc_name_is_compared_as_windows_reports_it():
    assert pc_key(" sklad-konstruktor-7 ") == "SKLAD-KONSTRUKT" == pc_key("SKLAD-KONSTRUKT")
    assert pc_key("Склад-1") == "СКЛАД-1"


def test_neither_the_command_nor_the_key_goes_over_plain_http(tokens_api):  # noqa: F811
    admin = _login("admin")
    secret = _secret(_command(admin))
    lan = {"Host": "192.0.2.10:8080"}
    refused = admin.post(f"{BASE}/install-token", json={"pc_name": "SKLAD-1"}, headers={**_csrf(admin), **lan})
    assert refused.status_code == 409 and "https" in refused.json()["detail"]
    body = {"install_token": secret, "machine_id": "m-1", "pc_name": "SKLAD-1"}
    assert TestClient(app).post(f"{BASE}/enroll", json=body, headers=lan).status_code == 409
    assert TestClient(app).post(f"{BASE}/enroll", json=body).status_code == 200, "not spent by the refusal"
    local = admin.post(f"{BASE}/install-token", json={"pc_name": "SKLAD-1"},
                       headers={**_csrf(admin), "Host": "127.0.0.1:8274"})
    assert "-Server 'http://127.0.0.1:8274'" in local.json()["command"], "the demo stand on this computer"


# --- who may re-key a PC --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("level", ["pm", "storekeeper"])
def test_a_right_to_scan_installs_a_new_pc_and_never_replaces_a_known_one(tokens_api, level):  # noqa: F811
    sessions, _ = tokens_api
    admin, person = _login("admin"), _person(sessions, "scanner", level)
    key = _install(person)
    assert _beat(key).status_code == 200
    refused = _enroll(_secret(_command(person)))
    assert refused.status_code == 403 and "выдаёт администратор" in refused.json()["detail"]
    assert _beat(key).status_code == 200, "the working key is untouched"
    with sessions() as session:
        [bound] = session.query(AgentTokenRow).all()
        spare = [row for row in session.query(IdentityApiTokenRow) if row.id != bound.token_id]
        assert not bound.retired and len(spare) == 1 and spare[0].revoked_at is not None
    replaced = _install(admin)
    assert _beat(key).status_code == 401 and _beat(replaced).status_code == 200


@pytest.mark.parametrize("known_by", ["key by hand", "revoked key", "report only"])
def test_a_pc_the_erp_has_ever_seen_is_a_known_one(tokens_api, known_by):  # noqa: F811
    sessions, _ = tokens_api
    admin, person = _login("admin"), _person(sessions, "scanner", "pm")
    issued = _issue(admin, scopes=("labels:print", "scan:upload"))
    assert _beat(_bearer(issued["token"])).status_code == 200
    if known_by == "revoked key":
        admin.post(f"/api/auth/api-tokens/{issued['id']}/revoke", headers=_csrf(admin))
    if known_by == "report only":
        with sessions() as session:
            session.query(AgentTokenRow).delete()
            session.commit()
    assert _enroll(_secret(_command(person))).status_code == 403
    assert _enroll(_secret(_command(admin))).status_code == 200


@pytest.mark.parametrize("change", [{"access_level": "pm"}, {"active": False}])
def test_the_issuer_is_judged_as_he_is_at_the_redemption(tokens_api, change):  # noqa: F811
    sessions, _ = tokens_api
    chief = _person(sessions, "chief", "superadmin")
    key = _install(_login("admin"))
    secret = _secret(_command(chief))
    with sessions() as session:
        row = session.query(IdentityUserRow).filter_by(login="chief").one()
        for field, value in change.items():
            setattr(row, field, value)
        session.commit()
    assert _enroll(secret).status_code == 403
    assert _beat(key).status_code == 200


# --- the two forms of a key and its term ----------------------------------------------------------------------------


def test_an_old_key_works_is_marked_and_keeps_its_term_until_the_reinstall(tokens_api):  # noqa: F811
    sessions, clock = tokens_api
    admin = _login("admin")
    issued = _issue(admin, scopes=("labels:print", "scan:upload"), days=365)
    old = _bearer(issued["token"])
    _install(admin, "m-2", "OFFICE-1")
    with sessions() as session:
        term = session.get(IdentityApiTokenRow, UUID(issued["id"])).expires_at
    clock.now += timedelta(days=100)
    assert _beat(old).status_code == 200
    assert TestClient(app).post(CLAIM, json={"machine_id": "m-1"}, headers=old).status_code == 200
    with sessions() as session:
        assert session.get(IdentityApiTokenRow, UUID(issued["id"])).expires_at == term, "not renewed"
    admin = _login("admin")  # the browser session is long over
    assert _pcs(admin)["SKLAD-1"]["old_key"] is True

    new = _install(admin)
    assert _beat(new).status_code == 200 and _beat(old).status_code == 401
    listed = _pcs(admin)
    assert listed["SKLAD-1"]["old_key"] is False and listed["SKLAD-1"]["live"] is True


def test_the_heartbeat_moves_the_term_at_most_once_a_day_and_silence_ends_the_key(tokens_api):  # noqa: F811
    sessions, clock = tokens_api
    key = _install(_login("admin"))

    def term():
        with sessions() as session:
            return as_utc(session.query(IdentityApiTokenRow).one().expires_at)

    first = term()
    assert first == as_utc(clock.now) + timedelta(days=AGENT_TOKEN_DAYS)
    clock.now += timedelta(hours=23)
    assert _beat(key).status_code == 200 and term() == first
    clock.now += timedelta(hours=2)
    assert _beat(key).status_code == 200 and term() == as_utc(clock.now) + timedelta(days=AGENT_TOKEN_DAYS)
    clock.now += timedelta(days=AGENT_TOKEN_DAYS)
    assert _beat(key).status_code == 401


def test_the_list_names_the_term_and_why_a_key_is_dead(tokens_api):  # noqa: F811
    sessions, clock = tokens_api
    admin = _login("admin")
    chief = _person(sessions, "chief", "superadmin")
    _beat(_install(admin, "m-1", "NEW-1"), "m-1", "NEW-1")
    old = _issue(admin, scopes=("labels:print", "scan:upload"), days=10)
    _beat(_bearer(old["token"]), "m-2", "OLD-2")
    gone = _issue(admin, scopes=("labels:print", "scan:upload"), days=30)
    _beat(_bearer(gone["token"]), "m-3", "GONE-3")
    _beat(_install(chief, "m-4", "CHIEF-4"), "m-4", "CHIEF-4")
    listed = _pcs(admin)
    assert (listed["NEW-1"]["key_state"], listed["NEW-1"]["days_left"], listed["NEW-1"]["old_key"]) == ("active", 90, False)
    assert (listed["OLD-2"]["key_state"], listed["OLD-2"]["days_left"], listed["OLD-2"]["old_key"]) == ("active", 10, True)
    assert listed["OLD-2"]["expires_at"].startswith("2026-10-15")

    admin.post(f"/api/auth/api-tokens/{gone['id']}/revoke", headers=_csrf(admin))
    with sessions() as session:
        session.query(IdentityUserRow).filter_by(login="chief").one().active = False
        session.query(AgentTokenRow).filter_by(machine_id="m-1").delete()
        session.commit()
    clock.now += timedelta(days=11)
    listed = _pcs(_login("admin"))
    assert {name: pc["key_state"] for name, pc in listed.items()} == {
        "NEW-1": "none", "OLD-2": "expired", "GONE-3": "revoked", "CHIEF-4": "issuer_closed"}
    assert all(pc["days_left"] is None and not pc["live"] for pc in listed.values())


@pytest.mark.parametrize("level", ["pm", "storekeeper"])
def test_the_list_of_pcs_is_the_administrators(tokens_api, level):  # noqa: F811
    sessions, _ = tokens_api
    person = _person(sessions, "scanner", level)
    assert person.get(f"{BASE}/pcs").status_code == 403
    assert set(person.get("/api/stock/scan/agents").json()) == {"agents", "offline_devices"}


def test_a_page_opened_by_name_over_http_gets_no_command(tokens_api):  # noqa: F811
    """Behind the proxy the request itself reads «http»: how the page was opened is the browser's Origin."""
    admin = _login("admin")

    def ask(origin):
        return admin.post(f"{BASE}/install-token", json={"pc_name": "SKLAD-1"}, headers={**_csrf(admin), "Origin": origin})

    refused = ask("http://testserver")
    assert refused.status_code == 409 and "https" in refused.json()["detail"]
    assert ask("https://testserver").status_code == 200


# --- the bench right ------------------------------------------------------------------------------------------------


# The bench right is listed by identity in its own change. REMOVE this marker (set it to False) with that change: while it
# is True the bench PC cannot be reinstalled, and the test below fails as soon as identity lists the right.
BENCH_RIGHT_NOT_ENABLED_YET = True


def test_identity_and_the_agent_name_the_bench_right_alike():
    """The scope is listed in `identity/application.py`; another spelling there would close the bench to every new key."""
    listed = [scope for scope in identity_application.API_TOKEN_SCOPES if "vna" in scope.lower()]
    assert listed == ([] if BENCH_RIGHT_NOT_ENABLED_YET else [VNA_CONTROL_SCOPE]), (
        f"identity lists {listed}, the agent asks for {VNA_CONTROL_SCOPE!r}; the right is here — drop the marker")


def test_the_bench_command_is_the_superadministrators_and_waits_for_the_scope(tokens_api, monkeypatch):  # noqa: F811
    sessions, _ = tokens_api
    admin, person = _login("admin"), _person(sessions, "scanner", "pm")
    body = {"pc_name": "OTK-1", "vna_control": True}
    assert person.post(f"{BASE}/install-token", json=body, headers=_csrf(person)).status_code == 403
    monkeypatch.delitem(identity_application.API_TOKEN_SCOPES, VNA_CONTROL_SCOPE, raising=False)
    early = admin.post(f"{BASE}/install-token", json=body, headers=_csrf(admin))
    assert early.status_code == 409 and "Прежний агент" in early.json()["detail"]
    monkeypatch.setitem(identity_application.API_TOKEN_SCOPES, VNA_CONTROL_SCOPE, "ВАЦ")
    _install(admin, "m-1", "OTK-1", vna_control=True)
    with sessions() as session:
        assert set(session.query(IdentityApiTokenRow).one().scopes) == {"labels:print", "scan:upload", VNA_CONTROL_SCOPE}


def _waiting_command(env):  # noqa: F811
    view = action(env, create(env).json(), "plan").json()
    return action(env, view, "start").json()


def test_the_bench_pc_is_rekeyed_only_with_the_bench_right_and_works_on(env, bench_scope):  # noqa: F811
    admin, old, _clock, sessions, *_ = env
    # S2VNA is closed: the last report offers no instrument at all — the PC is the bench all the same.
    silent = TestClient(app).post(BEAT, json={"machine_id": "pc-1", "pc_name": "PC-1", "version": "2.16.0",
                                              "vna_controls": {"version": 1, "devices": []}}, headers=old)
    assert silent.status_code == 200
    with sessions() as session:
        assert session.query(VnaControlRow).filter_by(machine_id="pc-1").count() == 0
    unmarked = admin.post(f"{BASE}/install-token", json={"pc_name": "pc-1"}, headers=_csrf(admin))
    assert unmarked.status_code == 409 and "Стенд ВАЦ" in unmarked.json()["detail"]
    # A command for another name does not get round it: the PC itself decides at the exchange.
    plain = _enroll(_secret(_command(admin, "PC-9")), "pc-1", "PC-9")
    assert plain.status_code == 403 and "Стенд ВАЦ" in plain.json()["detail"]
    control_heartbeat(old)  # the previous key still drives the bench

    key = _install(admin, "pc-1", "PC-1", vna_control=True)
    fresh = (admin, key, *env[2:])
    control_heartbeat(key)
    view = _waiting_command(fresh)
    command = poll(fresh).json()["job"]
    assert command["session_id"] == view["id"]
    done = TestClient(app).post(f"/api/stock/vna/commands/{command['id']}/result", json=answer(command),
                                headers={**key, "X-Agent-Machine-Id": "pc-1"})
    assert done.status_code == 200, done.text


def test_a_key_without_the_bench_right_gets_no_command_and_its_answer_is_refused(env):  # noqa: F811
    _admin, agent, _clock, sessions, *_ = env
    view = _waiting_command(env)
    command = poll(env).json()["job"]
    assert command, "the old key drives the bench"
    with sessions() as session:  # the same key as a current one: its install row carries its id
        token_id = session.query(AgentTokenRow).filter_by(machine_id="pc-1").one().token_id
        session.add(ScanAgentInstallRow(id=token_id, token_hash="0" * 64, created_by=uuid4(), created_by_name="Админ",
                                        created_at=env[2].now, expires_at=env[2].now, used_at=env[2].now, used_by_machine="pc-1"))
        session.commit()
    client, headers = TestClient(app), {**agent, "X-Agent-Machine-Id": "pc-1"}
    assert poll(env).json()["job"] is None
    session_url = f"/api/stock/vna/sessions/{view['id']}"
    for response in (
        client.post(f"/api/stock/vna/commands/{command['id']}/result", json=answer(command), headers=headers),
        client.get(session_url, headers=headers),
        client.get(f"{session_url}/deembed/{'a' * 64}", headers=headers),
        client.post(f"{session_url}/restored-locally", headers=headers,
                    json={"serial": "1", "sta_sha256": "a" * 64, "ckit_sha256": "a" * 64}),
    ):
        assert response.status_code == 403 and "Стенд ВАЦ" in response.json()["detail"]
    control_heartbeat(agent)
    with sessions() as session:
        assert session.query(VnaControlRow).filter_by(machine_id="pc-1").count() == 0, "no session is routed here"


def test_before_the_right_the_bench_pc_is_not_offered_a_reinstall(env, monkeypatch):  # noqa: F811
    admin, old, *_ = env
    monkeypatch.delitem(identity_application.API_TOKEN_SCOPES, VNA_CONTROL_SCOPE, raising=False)
    answer = admin.get(f"{BASE}/pcs").json()
    assert answer["bench_ready"] is False
    assert [pc["bench"] for pc in answer["pcs"] if pc["pc"] == "pc-1"] == [True]
    for wish in ({}, {"vna_control": True}):
        refused = admin.post(f"{BASE}/install-token", json={"pc_name": "PC-1", **wish}, headers=_csrf(admin))
        assert refused.status_code == 409 and "после включения права" in refused.json()["detail"]
    control_heartbeat(old)


def test_the_bench_follows_the_transfer_of_the_instrument(env):  # noqa: F811
    admin, _old, _clock, sessions, *_ = env
    second = _bearer(_issue(admin, scopes=("labels:print", "scan:upload"))["token"])
    assert _beat(second, "pc-2", "PC-2").status_code == 200
    with sessions() as session:
        session.query(VnaBindingRow).filter_by(machine_id="pc-1").update({"machine_id": "pc-2"})
        session.commit()
    listed = _pcs(admin)
    assert (listed["pc-1"]["bench"], listed["PC-2"]["bench"]) == (False, True)
