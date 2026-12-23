"""The exchange with a machine agent in both forms (workflows/machine_channel.py): the old agent with the new server, the
new agent with the new server (signed), the switch that stops taking the token form, and the card line. The new agent
with an old server — tools/machine-agent/tests/erp-channel.Tests.ps1."""

import json
import logging
import shutil
import socket
import subprocess
import threading
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from logging.handlers import BufferingHandler
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.shared.clock import SHOP_TZ
from app.shared.persistence import AuditEventRow
from app.workflows import machine_channel as channel
from tests.identity.test_api_tokens import _csrf, _issue, tokens_api  # noqa: F401
from tests.workflows.test_machines_api import LIST, REPORT, WORDS, _unit, machines_api  # noqa: F401

NEXT = "/api/production/machines/agent/writes/next"
EVENTS = "/api/production/machines/agent/events"
CARD = "/api/production/machines/card/ОБ.019"
AGENT = {"inventory": "ОБ.019", "machine_id": "guid-108"}
RUNNER = {**AGENT, "runner_version": "1.6.0"}
AGENT_DIR = Path(__file__).parents[3] / "tools" / "machine-agent"
# The same vector is checked by erp-channel.Tests.ps1: both sides compute one signature.
VECTOR = {"token": "erp_" + "A" * 43, "path": NEXT, "time": 1800000000, "nonce": "0123456789abcdef0123456789abcdef",
          "body": b'{"inventory":"\\u041e\\u0411.019"}', "answer": b'{"command":null}'}
VECTOR_REQUEST = "5c0e15b373e46b9962905c71a9a30f96.1800000000.0123456789abcdef0123456789abcdef.a75af7a97ec2b262ea9fcb4cb8898109ea6e4b4bc0c3d23d256416e7a2516021"
VECTOR_ANSWER = "1800000000.3805d2002253d3f22db9591d5372c74cce4a959181fbe28bc1e9c8c2bb0f3296"


@pytest.fixture(autouse=True)
def own_state(monkeypatch, tmp_path):
    monkeypatch.delenv(channel.SIGNED_ONLY_ENV, raising=False)
    monkeypatch.setattr(channel, "_NONCES", tmp_path / "nonces")
    channel._hashes.clear()
    channel._agreed.clear()


class Agent:
    """A signing agent: what erp-channel.ps1 does, in Python."""

    def __init__(self, secret: str, clock):
        self.key, self.clock, self.shift = sha256(secret.encode()).digest(), clock, 0
        self.http = TestClient(app)

    def headers(self, path: str, body: bytes, *, nonce: str | None = None, at: int | None = None, key=None) -> dict:
        key = key or self.key
        nonce, at = nonce or uuid4().hex, int(self.clock().timestamp()) + self.shift if at is None else at
        mac = channel.request_mac(key, "POST", path, at, nonce, body)
        return {"Authorization": f"{channel.SCHEME} {channel.key_id(key.hex())}.{at}.{nonce}.{mac}",
                "Content-Type": "application/json"}

    def post(self, path: str, payload: dict, **how):
        body = json.dumps(payload).encode()
        nonce = how.pop("nonce", None) or uuid4().hex
        answer = self.http.post(path, content=body, headers=self.headers(path, body, nonce=nonce, **how))
        answer.signed = self.checks(path, nonce, answer)
        return answer

    def checks(self, path: str, nonce: str, answer) -> bool:
        at, _, mac = answer.headers.get(channel.ANSWER_HEADER, "").partition(".")
        return bool(mac) and mac == channel.answer_mac(self.key, path, nonce, answer.status_code, int(at), answer.content)

    def report(self, seq=1, inventory="ОБ.019", registers=None, **extra):
        return self.post(REPORT, {"proto": 1, "inventory": inventory, "machine_id": "guid-108", "boot": "b", "seq": seq,
                                  "link": "ok", "registers": WORDS if registers is None else registers, **extra})


@pytest.fixture
def machine(machines_api):
    sessions, clock, admin, ob019, _ = machines_api
    secret = _issue(admin, scopes=("machine:report",), name="Мост ОБ.019", days=365)["token"]
    return sessions, clock, admin, ob019, secret, {"Authorization": f"Bearer {secret}"}


def _token_report(bearer, seq=1):
    return TestClient(app).post(REPORT, headers=bearer, json={
        "proto": 1, **AGENT, "boot": "b", "seq": seq, "link": "ok", "registers": WORDS})


def _queue(admin, key="length_mm", value="400"):
    answer = admin.post(CARD + "/write", json={"values": {key: value}, "confirm_state": 102}, headers=_csrf(admin))
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def _notes(sessions, unit):
    with sessions() as session:
        return [row.details for row in session.scalars(select(AuditEventRow).where(
            AuditEventRow.aggregate_id == unit, AuditEventRow.event_type == channel.EVENT)
            .order_by(AuditEventRow.occurred_at))]


def test_the_vector_both_sides_compute():
    digest = sha256(VECTOR["token"].encode()).hexdigest()
    mac = channel.request_mac(bytes.fromhex(digest), "POST", VECTOR["path"], VECTOR["time"], VECTOR["nonce"], VECTOR["body"])
    assert f"{channel.key_id(digest)}.{VECTOR['time']}.{VECTOR['nonce']}.{mac}" == VECTOR_REQUEST
    answer = channel.answer_mac(bytes.fromhex(digest), VECTOR["path"], VECTOR["nonce"], 200, VECTOR["time"], VECTOR["answer"])
    assert f"{VECTOR['time']}.{answer}" == VECTOR_ANSWER
    source = (AGENT_DIR / "tests" / "erp-channel.Tests.ps1").read_text(encoding="utf-8-sig")
    assert VECTOR_REQUEST in source and VECTOR_ANSWER in source


def test_old_agent_with_the_new_server_works_as_before(machine):
    sessions, _clock, admin, ob019, _secret, bearer = machine
    answer = _token_report(bearer)
    assert answer.json() == {"ok": True, "accepted": True, "bound": True}
    command = _queue(admin)
    http = TestClient(app)
    taken = http.post(NEXT, headers=bearer, json=AGENT)
    assert taken.json()["command"]["id"] == command
    done = http.post(f"{NEXT.rsplit('/', 1)[0]}/{command}/result", headers=bearer,
                     json={**AGENT, "ok": True, "readback": {"32": 40000, "33": 0}})
    assert done.json()["status"] == "done"
    assert all(channel.ANSWER_HEADER.lower() not in item.headers for item in (answer, taken, done))
    assert _notes(sessions, ob019) == []  # nothing is written for an agent that never signed
    shown = admin.get(f"{LIST}/{ob019}").json()["channel"]
    assert shown == {"signed": False, "signed_only": False, "text": "прежний, по токену — обновите агент на ПК"}


def test_new_agent_with_the_new_server_signs_both_ways_and_the_card_says_so(machine):
    sessions, clock, admin, ob019, secret, _ = machine
    agent = Agent(secret, clock)
    bound = agent.report()
    assert bound.signed and bound.json() == {"ok": True, "accepted": True, "bound": True}
    assert admin.get(f"{LIST}/{ob019}").json()["channel"]["text"] == \
        "снимки — подписанный; команды — прежний, по токену — обновите агент на ПК"
    clock.now += timedelta(seconds=25)
    assert agent.report(seq=2).json()["accepted"] is True
    command = _queue(admin)
    taken = agent.post(NEXT, RUNNER)
    assert taken.signed and taken.json()["command"]["id"] == command
    path = f"{NEXT.rsplit('/', 1)[0]}/{command}/result"
    done = agent.post(path, {**RUNNER, "ok": True, "readback": {"32": 40000, "33": 0}})
    assert done.signed and done.json() == {"status": "done", "error": ""}
    for seq in range(3, 6):
        assert agent.report(seq=seq).signed and agent.post(NEXT, RUNNER).json() == {"command": None}
    assert [(item["snapshots"], item["commands"]) for item in _notes(sessions, ob019)] == [
        ("signed", "token"), ("signed", "signed")]
    shown = admin.get(f"{LIST}/{ob019}").json()["channel"]
    assert shown == {"signed": True, "signed_only": False, "text": "подписанный, прежний тоже принимается"}
    texts = [item["text"] for item in admin.get(CARD).json()["journal"]]
    assert "Обмен агента станка с сервером: подписанный" in texts


def test_refusals_are_signed_too_and_say_the_same(machine):
    _sessions, clock, _admin, _ob019, secret, bearer = machine
    agent = Agent(secret, clock)
    agent.report()
    for path, payload, status in ((NEXT, {**RUNNER, "machine_id": "other"}, 403), (NEXT, {"inventory": "ОБ.019"}, 422),
                                  (f"{NEXT.rsplit('/', 1)[0]}/{uuid4()}/result", {**RUNNER, "ok": True}, 404)):
        answer = agent.post(path, payload)
        assert (answer.status_code, answer.signed) == (status, True)
        old = TestClient(app).post(path, headers=bearer, json=payload)
        assert (old.status_code, old.json()) == (status, answer.json()) and channel.ANSWER_HEADER.lower() not in old.headers


def test_a_wrong_signature_changes_nothing_and_leaves_the_command_in_the_queue(machine):
    sessions, clock, admin, _ob019, secret, _ = machine
    agent = Agent(secret, clock)
    agent.report()
    command = _queue(admin)
    body = json.dumps(RUNNER).encode()
    right = agent.headers(NEXT, body)
    other = agent.headers(REPORT, body)  # signed for another path
    stranger = agent.headers(NEXT, body, key=sha256(b"erp_other").digest())
    label = _issue(admin, scopes=("labels:print",), name="Печать")["token"]
    http = TestClient(app)
    for headers, content in ((right, body + b" "), (other, body), (stranger, body), (Agent(label, clock).headers(NEXT, body), body),
                             ({**right, "Authorization": right["Authorization"][:-1]}, body),
                             ({**right, "Authorization": channel.SCHEME}, body)):
        answer = http.post(NEXT, content=content, headers=headers)
        assert answer.status_code == 401 and channel.ANSWER_HEADER.lower() not in answer.headers
    with sessions() as session:
        assert session.scalar(select(commands.MachineWriteRow.status)) == "queued"
    assert agent.post(NEXT, RUNNER).json()["command"]["id"] == command


def test_a_request_is_good_once_and_for_a_short_time(machine):
    _sessions, clock, admin, _ob019, secret, _ = machine
    agent = Agent(secret, clock)
    agent.report()
    body = json.dumps(RUNNER).encode()
    headers = agent.headers(NEXT, body)
    http = TestClient(app)
    assert http.post(NEXT, content=body, headers=headers).status_code == 200
    command = _queue(admin)
    again = http.post(NEXT, content=body, headers=headers)
    assert again.status_code == 401 and "уже был" in again.json()["detail"]
    agent.shift = -channel.WINDOW - 1  # the clock of the PC is behind
    late = agent.post(NEXT, RUNNER)
    assert late.status_code == 401 and late.signed  # signed: it brings the server's time
    agent.shift += int(late.headers[channel.ANSWER_HEADER].split(".")[0]) - (int(clock().timestamp()) + agent.shift)
    assert agent.post(NEXT, RUNNER).json()["command"]["id"] == command


def test_the_window_is_counted_in_instants_when_the_clocks_go_back(machine):
    """25.10.2026 the shop wall clock goes 02:59:50 → 02:00:00: an old request stays old, a fresh one is fresh."""
    _sessions, clock, _admin, _ob019, secret, _ = machine
    clock.now = datetime(2026, 10, 25, 0, 59, 50, tzinfo=UTC).astimezone(SHOP_TZ)
    agent = Agent(secret, clock)
    assert agent.report().status_code == 200
    sent = int(clock().timestamp())
    clock.now = datetime(2026, 10, 25, 1, 0, 10, tzinfo=UTC).astimezone(SHOP_TZ)
    assert agent.post(NEXT, RUNNER, at=sent).status_code == 200  # 20 s old
    clock.now = datetime(2026, 10, 25, 1, 59, 50, tzinfo=UTC).astimezone(SHOP_TZ)  # the same wall time, an hour later
    assert agent.post(NEXT, RUNNER, at=sent).status_code == 401


def test_used_requests_are_remembered_across_processes_and_forgotten_later(tmp_path):
    assert channel._first_use(1000, "a" * 32, 1000) and not channel._first_use(1000, "a" * 32, 1001)
    assert channel._first_use(1000, "b" * 32, 1000)
    assert channel._first_use(2000, "a" * 32, 2000)
    assert [item.name for item in channel._NONCES.iterdir()] == [str(2000 // channel._BUCKET)]
    # Two processes at the same moment: the file is made by exactly one of them.
    won, gate = [], threading.Barrier(8)

    def use():
        gate.wait()
        won.append(channel._first_use(2001, "c" * 32, 2001))

    threads = [threading.Thread(target=use) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(won) == [False] * 7 + [True]


def test_a_revoked_or_expired_token_signs_nothing(machine):
    _sessions, clock, admin, _ob019, secret, _ = machine
    agent = Agent(secret, clock)
    assert agent.report().status_code == 200
    token = admin.get("/api/auth/api-tokens").json()["tokens"][0]
    assert token["last_used_at"]
    assert admin.post(f"/api/auth/api-tokens/{token['id']}/revoke", headers=_csrf(admin)).status_code == 200
    refused = agent.report(seq=2)
    assert refused.status_code == 401 and refused.signed  # signed: the agent takes it as a refusal and waits a minute
    assert refused.json() == _token_report({"Authorization": f"Bearer {secret}"}, seq=2).json()


def test_the_switch_refuses_the_token_form_of_the_named_machine_only(machine, monkeypatch):
    sessions, clock, admin, ob019, secret, bearer = machine
    with sessions.begin() as session:
        press = _unit(session, "ОБ.099.1", "Пресс")
    assert _token_report(bearer).status_code == 200
    press_token = {"Authorization": "Bearer " + _issue(admin, scopes=("machine:report",), name="Пресс 1")["token"]}
    press_report = {"proto": 1, "inventory": "ОБ.099.1", "machine_id": "press", "boot": "b", "link": "ok", "registers": {}}
    command = _queue(admin)
    monkeypatch.setenv(channel.SIGNED_ONLY_ENV, " об.019 , ОБ.099.2")
    http = TestClient(app)
    for path, payload in ((REPORT, {"proto": 1, **AGENT, "boot": "b", "seq": 9, "link": "ok"}), (NEXT, AGENT),
                          (f"{NEXT.rsplit('/', 1)[0]}/{command}/result", {**AGENT, "ok": True})):
        answer = http.post(path, headers=bearer, json=payload)
        assert answer.status_code == 403 and "только подписанный обмен" in answer.json()["detail"]
    assert "не принимается" in admin.get(f"{LIST}/{ob019}").json()["channel"]["text"]
    # Another machine is not touched, and the signing agent of this one goes on.
    assert http.post(REPORT, headers=press_token, json={**press_report, "seq": 1}).status_code == 200
    agent = Agent(secret, clock)
    assert agent.report(seq=10).status_code == 200
    assert agent.post(NEXT, RUNNER).json()["command"]["id"] == command
    clock.now += timedelta(seconds=25)
    agent.post(NEXT, RUNNER)
    assert admin.get(f"{LIST}/{ob019}").json()["channel"] == {
        "signed": True, "signed_only": True, "text": "только подписанный"}
    monkeypatch.setenv(channel.SIGNED_ONLY_ENV, "ОБ.099.1")
    assert http.post(REPORT, headers=press_token, json={**press_report, "seq": 2}).status_code == 403
    assert http.post(EVENTS, headers=press_token, json={"proto": 1, "inventory": "ОБ.099.1", "machine_id": "press"}).status_code == 403
    assert admin.get(f"{LIST}/{press}").json()["channel"]["signed_only"] is True


def test_a_form_that_flips_does_not_flood_the_journal(machine):
    sessions, clock, _admin, ob019, secret, bearer = machine
    agent = Agent(secret, clock)
    for seq in range(1, 21, 2):
        assert agent.report(seq=seq).status_code == 200 and _token_report(bearer, seq=seq + 1).status_code == 200
    assert len(_notes(sessions, ob019)) == 1
    clock.now += timedelta(seconds=25)
    assert _token_report(bearer, seq=30).status_code == 200
    clock.now += timedelta(seconds=25)
    assert agent.report(seq=31).status_code == 200
    assert [item["snapshots"] for item in _notes(sessions, ob019)] == ["signed", "token", "signed"]


def test_a_polling_agent_reads_the_journal_once_a_minute(machine, monkeypatch):
    sessions, clock, admin, ob019, secret, bearer = machine
    reads, last = [], channel._last
    monkeypatch.setattr(channel, "_last", lambda *args: reads.append(1) or last(*args))
    assert _token_report(bearer).status_code == 200
    http = TestClient(app)
    for second in range(2, 60, 2):  # an agent of the token form, no channel event at all
        clock.now += timedelta(seconds=2)
        assert _token_report(bearer, seq=second).status_code == 200
        assert http.post(NEXT, headers=bearer, json=AGENT).status_code == 200
    assert len(reads) == 2  # snapshots and commands, once each
    clock.now += timedelta(seconds=60)
    assert _token_report(bearer, seq=100).status_code == 200 and len(reads) == 3
    assert _notes(sessions, ob019) == []


def test_a_line_of_another_process_is_put_right_within_a_minute(machine):
    """This process saw «signed»; another one took one token request and wrote it. The line does not stay on «token»."""
    sessions, clock, _admin, ob019, secret, bearer = machine
    agent = Agent(secret, clock)
    agent.report(seq=1)
    clock.now += timedelta(seconds=25)
    agent.report(seq=2)
    mine = dict(channel._agreed)
    assert mine
    clock.now += timedelta(seconds=25)
    assert _token_report(bearer, seq=3).status_code == 200
    channel._agreed.clear()
    channel._agreed.update(mine)  # what this process still believes
    assert agent.report(seq=4).status_code == 200 and _notes(sessions, ob019)[-1]["snapshots"] == "token"
    clock.now += timedelta(seconds=40)
    assert agent.report(seq=5).status_code == 200 and _notes(sessions, ob019)[-1]["snapshots"] == "signed"


def test_the_card_follows_the_refused_requests_of_the_machines_own_token(machine, monkeypatch):
    """Signed, then installed again with the token form while the switch is on: the card says it is not accepted."""
    sessions, clock, admin, ob019, secret, bearer = machine
    agent = Agent(secret, clock)
    agent.report()
    clock.now += timedelta(seconds=25)
    agent.post(NEXT, RUNNER)
    monkeypatch.setenv(channel.SIGNED_ONLY_ENV, "ОБ.019")
    line = lambda: admin.get(f"{LIST}/{ob019}").json()["channel"]["text"]  # noqa: E731
    clock.now += timedelta(seconds=25)
    stranger = {"Authorization": "Bearer " + _issue(admin, scopes=("machine:report",), name="Чужой")["token"]}
    assert _token_report(stranger, seq=5).status_code == 403 and line() == "только подписанный"
    for _ in range(3):
        assert _token_report(bearer, seq=5).status_code == 403
    clock.now += timedelta(seconds=25)
    for _ in range(3):
        assert TestClient(app).post(NEXT, headers=bearer, json=AGENT).status_code == 403
    assert line() == "прежний, по токену — не принимается, обновите агент на ПК"
    assert len(_notes(sessions, ob019)) == 4
    with sessions() as session:
        assert session.get(rules.MachineSnapshotRow, ob019).seq == 1  # nothing of a refused request is stored


def test_an_unknown_name_in_the_switch_is_said_at_start_and_in_the_list(machine, monkeypatch):
    _sessions, _clock, admin, _ob019, _secret, bearer = machine
    # A logger of this test: a migration test earlier in the same worker runs alembic's fileConfig, which switches off
    # every logger the process already has (production migrates in its own process).
    kept = BufferingHandler(capacity=100)
    own = logging.Logger(channel.__name__)
    own.addHandler(kept)
    monkeypatch.setattr(channel, "log", own)
    for value in ("", " ", "ОБ.019", " об.019 , ОБ.099.1,"):
        monkeypatch.setenv(channel.SIGNED_ONLY_ENV, value)
        channel.warn_unknown_names()
        assert "notice" not in admin.get(LIST).json()
    assert not kept.buffer
    for value, name in (("OБ.019", "OБ.019"), ("ОБ.099.1, ОБ.019;ОБ.099.2", "ОБ.019;ОБ.099.2")):  # a Latin O; a «;»
        monkeypatch.setenv(channel.SIGNED_ONLY_ENV, value)
        kept.buffer.clear()
        channel.warn_unknown_names()
        assert [record.levelname for record in kept.buffer] == ["WARNING"]
        assert name in kept.buffer[0].getMessage() and channel.SIGNED_ONLY_ENV in kept.buffer[0].getMessage()
        assert admin.get(LIST).json()["notice"] == \
            f"В выключателе подписанного обмена названо неизвестное: {name} — проверьте номер станка"
        assert _token_report(bearer, seq=1).status_code == 200  # the machine itself stays open, and that is said


def test_the_token_change_in_the_order_of_the_rollout(machine):
    """docs/feature-flags.md: revoke the old token, release, install with the new one — the running old agent cannot
    take the binding back in between."""
    sessions, clock, admin, _ob019, secret, bearer = machine
    old = Agent(secret, clock)
    assert old.report().status_code == 200
    token = admin.get("/api/auth/api-tokens").json()["tokens"][0]
    fresh = Agent(_issue(admin, scopes=("machine:report",), name="Новый")["token"], clock)
    assert admin.post(f"/api/auth/api-tokens/{token['id']}/revoke", headers=_csrf(admin)).status_code == 200
    with sessions.begin() as session:
        assert rules.release(session, "ОБ.019")
    assert old.report(seq=2).status_code == 401 and _token_report(bearer, seq=2).status_code == 401
    assert fresh.report().json()["bound"] is True


@pytest.mark.skipif(shutil.which("powershell.exe") is None, reason="Windows PowerShell runs the agent")
@pytest.mark.parametrize("form", ["signed", "token"])
def test_the_real_agent_script_talks_to_the_real_server(machine, tmp_path, form):
    """ob019-writer.ps1 (both its functions `Send-Report` and `Step-Commands`) over HTTP; the Modbus service is a stub."""
    sessions, clock, admin, ob019, secret, bearer = machine
    clock.now = clock.now.replace(microsecond=0)
    assert _token_report(bearer).status_code == 200
    command = _queue(admin)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    (tmp_path / "token").write_text(secret, encoding="ascii")
    script = tmp_path / "run.ps1"
    script.write_text(f"""
. '{AGENT_DIR / "ob019-writer.ps1"}' -Server 'http://127.0.0.1:{port}' -TokenPath '{tmp_path / "token"}' -LogPath '{tmp_path / "a.log"}' -Channel {form}
function Get-MachineId {{ 'guid-108' }}
function Invoke-MbdLine([string]$Line) {{
    $request = $script:Json.DeserializeObject($Line)
    if ($request['cmd'] -eq 'version') {{ return '{{"ok":true,"result":{{"version":"1.5.2"}}}}' }}
    if ($request['cmd'] -eq 'read') {{ return '{{"ok":true,"result":{{"values":[102]}}}}' }}
    return ConvertTo-JsonLite @{{ ok = $true; result = @{{ readback = $request['values'] }} }}
}}
$token = [IO.File]::ReadAllText($TokenPath)
$snapshot = @{{ link = 'ok'; error = ''; registers = @{{ '766' = 102 }} }}
Write-Output ('report ' + (Send-Report (ConvertTo-JsonLite (New-Report $snapshot 'boot-ps' 1L)) $token))
Write-Output ('command ' + (Step-Commands $token)['ok'])
""", encoding="utf-8-sig")
    try:
        run = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                             capture_output=True, text=True, timeout=90)
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    log = (tmp_path / "a.log").read_text(encoding="utf-8-sig") if (tmp_path / "a.log").exists() else ""
    assert run.stdout.split("\n")[:2] == ["report 200", "command True"], (run.stdout, run.stderr, log)
    with sessions() as session:
        row = session.get(commands.MachineWriteRow, UUID(command))
        assert (row.status, row.readback) == ("done", {"32": 40000, "33": 0})
        assert session.get(rules.MachineLinkRow, ob019).bridge_version == "1.3.0"
    assert bool(_notes(sessions, ob019)) is (form == "signed")
