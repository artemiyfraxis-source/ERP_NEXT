"""«ВАЦ — рабочее место» end to end: the S5 screen's API against a stub protocol-v2 agent (S3 + S4)."""

import base64
import hashlib
from pathlib import Path
import re
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, update

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork)
from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_check_api import ANNULS
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_checks import KitStandard, kit_response
from app.modules.production import vna_bench as bench
from app.modules.production.vna_bench_protocol import screen_hash
from app.modules.production.vna_deembed import swapped
from app.modules.production.vna_dsp import TRACES, TwoPort, read_touchstone, remove_fixture_chains, write_touchstone
from app.modules.production.vna_screen_infrastructure import VnaScreenRepository
from app.modules.production.vna_screens import screen as bench_screen
from app.modules.production.vna_session_infrastructure import (VnaBenchItemRow, VnaCommandRow, VnaSessionRepository,
                                                               VnaSessionRow)
from app.modules.production.vna_sessions import Profile
from app.modules.warehouse.devices import DeviceRow, VnaBindingRow, VnaControlRow
from app.modules.warehouse.label_jobs import LabelAgentRow, LabelJobRow
from app.shared.clock import as_utc
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.vna_bench_api import _agent_code
from app.workflows import vna_bench_checks as checks
from app.workflows.vna_bench_checks import KIT_AGENT
from tests.evidence_guards import evidence_unlocked
from tests.identity.test_api_tokens import _bearer, _csrf, _issue, _login, tokens_api  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_vna_control_infrastructure import stored_curve
from tests.warehouse.test_vna_jobs import CLAIM, HEARTBEAT, NAME, S2_INSTRUMENT, capture  # noqa: F401

URL = "/api/production/vna-bench"
SERIAL, ACM_SERIAL = "26030095", "26140008"
OPS = ["device_status", "apply_screen", "acm_confidence", "store_memory", "release", "read_kit"]
TEMPS = {"vna_c": [30.0, 30.5], "acm_c": 29.8}
OVER_A_SCREEN = "ВАЦ: ВАЦ: проверка чтением не совпала: CALCulate(1).SELected.LIMit.DATA"
# The 6650F27 that S2VNA 26.2.2 carries built in, in its order: a plug (-M-) and a socket (-F-) of the open and of the short, one
# description for both loads and one for all the thrus. The numbers are of the passport (раздел 7), the same for both connectors.
KIT = [dict(type=kind, label=f"{kind} -{letter}-", **model) for kind, model in (
    ("OPEN", dict(delay=29.243e-12, loss=2.2e9, c=(49.433, -310.13, 23.168, -0.15966))),
    ("SHORT", dict(delay=31.785e-12, loss=2.36e9, l=(2.0765, -108.54, 2.1705, -0.01)))) for letter in "MF"] + [
        dict(type="LOAD", label="BROADBAND LOAD"), dict(type="THRU", label="THRU")]


def port(series="3.5mm", male=True, maximum=26.5):
    return RfInterface(series, "вилка" if male else "розетка", "штырь" if male else "гнездо", 50, maximum, True, "Паспорт")


def control_heartbeat(agent, *, protocol=2, ops=OPS, version="2.14.0"):
    data = dict(machine_id="pc-1", pc_name="ОТК-ВАЦ", version=version, vna=dict(name=NAME, ready=True),
                vna_control=dict(version=protocol, methods=["acm"], **({"ops": ops} if protocol == 2 else {})))
    response = TestClient(app).post(HEARTBEAT, json=data, headers=agent)
    assert response.status_code == 200, response.text


def touchstone(frequencies, s11, s21, s12=None, s22=None):
    s12, s22 = s12 or s21, s22 or s11
    lines = ["# HZ S RI R 50"]
    for i, f in enumerate(frequencies):
        values = [s11[i], s21[i], s12[i], s22[i]]
        lines.append(" ".join([repr(f)] + [f"{v.real!r} {v.imag!r}" for v in values]))
    return ("\n".join(lines) + "\n").encode()


def grid(profile):
    count = profile["points"]
    return [profile["start_hz"] + (profile["stop_hz"] - profile["start_hz"]) * i / (count - 1) for i in range(count)]


def gamma(vswr):
    return complex((vswr - 1) / (vswr + 1), 0)


AGENT_PS1 = Path(__file__).parents[3] / "tools" / "print-agent" / "agent.ps1"


def agent_lease_rule() -> tuple[set[str], set[str]]:
    """The real agent's Assert-VnaLease, read from agent.ps1: states it refuses every command in, and the only ops it
    still runs while `aborting`. The stub applies it, so a server flow the agent would refuse cannot pass here."""
    body = re.search(r"function Assert-VnaLease \{(.*?)\n\}", AGENT_PS1.read_text(encoding="utf-8"), re.S).group(1)
    names = lambda text: set(re.findall(r"'([a-z_]+)'", text))  # noqa: E731
    refused = re.search(r"\$Status\.state -in @\(([^)]*)\)", body).group(1)
    aborting = re.search(r"\$Status\.state -eq 'aborting' -and \$Command\.op -notin @\(([^)]*)\)", body).group(1)
    return names(refused), names(aborting)


class Agent:
    """A stub of agent 2.14.0: answers every op with a valid receipt; the test sets what is connected. With adapters on the
    item it downloads their networks from ERP and returns the sweep S2VNA de-embeds (`s2vna_skew` spoils its S11)."""

    def __init__(self, env):
        self.env, self.dut_vswr, self.temps, self.acm_serial = env, 1.02, dict(TEMPS), ACM_SERIAL
        self.dut_s21 = 0.99   # |S21| = |S12| of the default DUT
        self.connected = None   # None: the default DUT; ("kit", definition) or ("load",) or ("thru",)
        self.confidence_offset = 0.0
        self.errors = {}
        self.lost_correction = ()   # traces whose device_status correction is not «Кор»
        self.corrupt = 0   # the next N sweeps come back unreadable: refused, nothing counted, the same connection again
        self.s2vna_skew = 0.0
        self.downloads = []
        self.deembed_fails = ""   # S2VNA did not take the network: the agent says why and sweeps without it
        self.screen_on = None     # the ERP screen on S2VNA; None — the profile's own four traces
        self.applied = None       # owner.json of the agent: the last screen it put on in this session

    def sweep(self, profile):
        if self.corrupt:
            self.corrupt -= 1
            return b"# HZ S RI R 50\n1 nan 0 0 0 0 0 0 0\n"
        f = grid(profile)
        n = len(f)
        if self.connected and self.connected[0] == "kit":
            standard = KitStandard(**self.connected[1])
            model = [kit_response(standard, hz) for hz in f]
            if standard.type == "THRU":
                return touchstone(f, [0j] * n, model)
            return touchstone(f, model, [complex(1e-6)] * n, [complex(1e-6)] * n, model)
        if self.connected == ("load",):
            return touchstone(f, [complex(0.005)] * n, [complex(1e-6)] * n)
        if self.connected == ("thru",):
            return touchstone(f, [complex(0.005)] * n, [complex(0.99)] * n)
        return touchstone(f, [gamma(self.dut_vswr)] * n, [complex(self.dut_s21)] * n)

    def answer(self, command):
        op, args = command["op"], command["args"]
        result = dict(serial=SERIAL)
        if op in self.errors:
            return dict(session_id=command["session_id"], expected_version=command["expected_version"],
                        expected_step=command["expected_step"], error=self.errors[op])
        if refusal := self.screen_refusal(op, args):
            return dict(session_id=command["session_id"], expected_version=command["expected_version"],
                        expected_step=command["expected_step"], error=refusal)
        if op == "prepare":
            self.applied = None
            result.update(ready=True, backup_id=str(uuid4()), state_saved=True, kit_assignments_saved=True)
        elif op == "apply_profile":
            self.screen_on = None
            result.update(profile=args["profile"])
        elif op == "begin_calibration":
            result.update(kit_fingerprint=args["kit_fingerprint"], definition_hash="a" * 64)
        elif op == "acm_calibrate":
            result.update(acquired=True, module_serial=args["module_serial"], module_min_hz=1e5, module_max_hz=20e9)
        elif op == "save_calibration":
            result.update(method=args["method"], correction={t: "COR" for t in args["traces"]})
        elif op == "acm_confidence":
            f = grid(args["profile"])
            memory = {t: [[0.5, 0.0]] * len(f) for t in args["profile"]["traces"]}
            data = {t: [[0.5 * (1 + self.confidence_offset), 0.0]] * len(f) for t in args["profile"]["traces"]}
            result.update(module_serial=args["module_serial"], frequencies_hz=f, data=data, memory=memory,
                          temperatures=self.temps)
        elif op == "device_status":
            result.update(name=NAME, ready=True, warmup_min=55.0, temperatures=self.temps,
                          acm=dict(model="ACM2520", serial=self.acm_serial, min_hz=1e5, max_hz=20e9) if self.acm_serial else None,
                          correction={t: "OFF" if t in self.lost_correction else "COR" for t in ("S11", "S21", "S12", "S22")},
                          screen_hash=None)
        elif op == "apply_screen":
            self.screen_on = self.applied = args["screen_hash"]
            result.update(screen=args["screen"], screen_hash=args["screen_hash"])
            if "deembed" in args and not (self.deembed_fails and args["deembed"]["ports"]):
                result.update(deembed_hash=args["deembed"]["hash"])
            elif "deembed" in args:
                result.update(deembed_warning=self.deembed_fails)
        elif op == "capture":
            traces = args["profile"]["traces"]
            result.update(profile=args["profile"], correction={t: "COR" for t in traces}, temperatures=self.temps,
                          screen_hash=args["screen_hash"], artifacts=[dict(
                              file_name="trace.s2p", traces=traces,
                              content_base64=base64.b64encode(raw := self.sweep(args["profile"])).decode())])
            if args.get("deembed") and self.deembed_fails:
                result.update(deembed_warning=self.deembed_fails)
            elif args.get("deembed"):
                result.update(deembed_hash=args["deembed"]["hash"], deembedded=dict(
                    file_name="s2vna-deembedded.s2p", traces=traces,
                    content_base64=base64.b64encode(self.s2vna(command, raw)).decode()))
        elif op == "store_memory":
            result.update(screen_hash=args["screen_hash"], memorized=args["traces"])
        elif op == "read_kit":
            result.update(label=args["label"], standards=KIT)
        elif op == "release":
            result.update(released=True, continuous=True, screen_hash=args["screen_hash"])
        elif op == "abort":
            result.update(stopped=True, calibration_cleared=True)
        elif op == "restore":
            result.update(restored=True)
        return dict(session_id=command["session_id"], expected_version=command["expected_version"],
                    expected_step=command["expected_step"], result=result)

    def screen_refusal(self, op, args) -> str:
        """What agent.ps1 refuses about the screen: a calibration begins on the profile's own traces and limit lines only
        (Assert-S2Profile; СИ.002, 17.12.2026 15:43), a sweep and a memory — on the very screen they name
        (Assert-S2BenchReady), a release names the last screen put on in this session."""
        if op == "begin_calibration" and self.screen_on:
            return OVER_A_SCREEN
        if op in ("capture", "store_memory") and args["screen_hash"] != self.screen_on:
            return "ВАЦ: экран S2VNA изменён после настройки из ERP; повторите настройку экрана из ERP"
        if op == "release" and args["screen_hash"] not in (None, self.applied):
            return "ВАЦ: экран ERP с этим отпечатком не применялся в этой сессии"
        return ""

    def network(self, command, sha256):
        response = TestClient(app).get(f"/api/stock/vna/sessions/{command['session_id']}/deembed/{sha256}",
                                       headers={**self.env["agent"], "X-Agent-Machine-Id": "pc-1"})
        assert response.status_code == 200, response.text
        assert hashlib.sha256(response.content).hexdigest() == sha256
        self.downloads.append(sha256)
        return read_touchstone(response.content, "port.s2p")

    def s2vna(self, command, raw: bytes) -> bytes:
        """S2VNA's fixture simulator: each port network's port 1 faces its VNA port; points above the files stay raw."""
        data = read_touchstone(raw, "raw.s2p")
        networks = {p["port"]: self.network(command, p["sha256"]) for p in command["args"]["deembed"]["ports"]}
        count = min(len(n.frequencies) for n in networks.values())
        f = data.frequencies[:count]
        head = TwoPort.from_traces(f, {t: data.trace(t)[:count] for t in TRACES})
        on = {p: TwoPort.from_traces(f, {t: n.trace(t)[:count] for t in TRACES}) for p, n in networks.items()}
        done = remove_fixture_chains(head, [on[1]] if 1 in on else [], [swapped(on[2])] if 2 in on else [])
        traces = {t: list(done.trace(t)) + list(data.trace(t)[count:]) for t in TRACES}
        traces["S11"] = [v * (1 + self.s2vna_skew) for v in traces["S11"]]
        return write_touchstone(TwoPort.from_traces(data.frequencies, traces)).encode()

    def poll(self):
        response = TestClient(app).post(CLAIM, json=dict(machine_id="pc-1", kinds=["vna_control"],
                                                         observed_vna_serial=SERIAL), headers=self.env["agent"])
        assert response.status_code == 200, response.text
        return response.json()["job"]

    def assert_lease(self, command):
        """What the agent checks before touching the device (Assert-VnaLease): the session status it reads back."""
        response = TestClient(app).get(f"/api/stock/vna/sessions/{command['session_id']}",
                                       headers={**self.env["agent"], "X-Agent-Machine-Id": "pc-1"})
        assert response.status_code == 200, response.text
        status, (refused, aborting_ops) = response.json(), agent_lease_rule()
        assert status["lease_held"] and status["state"] not in refused, (command["op"], status["state"])
        assert status["state"] != "aborting" or command["op"] in aborting_ops, (command["op"], status["state"])

    def send(self, command, payload=None):
        return TestClient(app).post(f"/api/stock/vna/commands/{command['id']}/result", json=payload or self.answer(command),
                                    headers={**self.env["agent"], "X-Agent-Machine-Id": "pc-1"})

    def drive(self, limit=60):
        """Execute every queued command until the session waits for the operator."""
        for _ in range(limit):
            command = self.poll()
            if command is None:
                return
            assert command["protocol_version"] == 2
            self.assert_lease(command)
            response = self.send(command)
            assert response.status_code == 200, response.text
        pytest.fail("Агент не дождался паузы")


@pytest.fixture()
def env(capture, monkeypatch):  # noqa: F811
    admin, agent, clock, sessions = capture
    control_heartbeat(agent)
    monkeypatch.setattr(app.state, "production_uow_factory", lambda: SqlAlchemyProductionUnitOfWork(sessions), raising=False)
    # The bench GETs (state, history, targets, passport) read through the read-only unit of work: any write, flush or
    # row lock on their path raises here instead of being swallowed.
    monkeypatch.setattr(app.state, "production_read_uow_factory", lambda: SqlAlchemyProductionReadUnitOfWork(sessions),
                        raising=False)
    ids = dict(acm=uuid4(), cable1=uuid4(), cable2=uuid4(), dut=uuid4(), standard=uuid4(), kit=uuid4())
    vna = UUID(S2_INSTRUMENT)
    with sessions() as session:
        def card(key, number, name, parent=vna, serial=""):
            session.add(ProductionInstrumentRow(id=ids[key], version=1, inventory_number=number, name=name,
                        instrument_type="Оснастка", kind="Принадлежность", status="Действует", parent_id=parent,
                        serial_number=serial))
        session.get(ProductionInstrumentRow, vna).doc_designation = "S50180"   # the model gives U (табл. 23)
        card("acm", "СИ.104", "АКМ ACM2520-111", serial=ACM_SERIAL)
        card("cable1", "СИ.100", "Кабель C50SMNM.2 порт 1")
        card("cable2", "СИ.101", "Кабель C50SMNM.2 порт 2")
        card("dut", "СИ.035", "Переход коаксиальный ADP1A 3,5 мм", parent=None, serial="N8B035")
        card("standard", "СИ.009", "Переход коаксиальный ADP1A 3,5 мм", parent=None, serial="N8B140")
        card("kit", "СИ.003", "Набор мер 6650F27", parent=None, serial="K1")
        session.flush()
        rf = RfRepository(session)
        rf.save(vna, RfDetails((port("N", False, 18), port("N", False, 18)), "vna", True, "Паспорт", 0.0001, 200001))
        rf.save(ids["acm"], RfDetails((port(male=False), port(male=False)), "auto_calibration", True, "Паспорт"))
        for key in ("cable1", "cable2"):
            rf.save(ids[key], RfDetails((port("N"), port(male=False)), "test_cable", True, "Паспорт"))
        for key in ("dut", "standard"):
            rf.save(ids[key], RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        rf.save(ids["kit"], RfDetails((port(), port(male=False)), "solt_kit", True, "Паспорт", kit_definition="6650F27-full"))
        session.commit()
    data = dict(admin=admin, agent=agent, clock=clock, sessions=sessions, ids=ids)
    data["stub"] = Agent(data)
    return data


def post(env, path, body=None, expect=200):
    response = env["admin"].post(URL + path, json=body if body is not None else {}, headers=_csrf(env["admin"]))
    assert response.status_code == expect, response.text
    return response.json()


def state(env):
    response = env["admin"].get(URL + "/state")
    assert response.status_code == 200, response.text
    return response.json()


def session_path(view, tail=""):
    return f"/sessions/{view['session']['id']}{tail}"


def calibrate(env):
    view = post(env, "/sessions")
    assert view["session"]["command"]["label"] == "сохранение настроек оператора"
    env["stub"].drive()
    view = state(env)
    # 26.11.2026: one step — the ACM calibration; no confidence test, no LOAD (owner's decision).
    assert [s["key"] for s in view["session"]["steps"]] == ["calibration"]
    assert view["session"]["steps"][0]["status"] == "pending" and not view["calibration"]["valid"]
    with env["sessions"]() as session:   # 01.12.2026: opening never calibrates — only the click does
        assert "acm_calibrate" not in [s["op"] for s in session.scalar(select(VnaSessionRow.steps))]
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return assert_calibrated(env, state(env))


def assert_calibrated(env, view):
    """The ACM calibration alone made the session valid: one passed step, temperatures from the device reading after
    it, and a «только калибровка» journal row."""
    assert [(s["key"], s["status"]) for s in view["session"]["steps"]] == [("calibration", "passed")], view["session"]
    assert view["calibration"]["valid"] and view["calibration"]["temperatures"] == env["stub"].temps
    with env["sessions"]() as session:
        check = session.get(VnaCheckRow, session.get(VnaSessionRow, UUID(view["session"]["id"])).calibration_check_id)
        assert (check.kind, check.passed, check.confidence_passed, check.load_p1_vswr, check.load_p2_vswr) == (
            "session", True, None, None, None)
        assert check.note == "доверительный тест и LOAD отменены решением владельца 26.11.2026"
    return view


def start_old_flex(env):
    """A bend check started before the owner dropped it (26.11.2026): the endpoint refuses a new one, so its steps are
    added as the old code added them — an open old session may still finish it, history must still render."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state == "ready"))
        steps = bench.item_steps(Profile.model_validate(row.snapshot["profile"]),
                                 bench_screen(VnaScreenRepository(session).default("load")), None, bench.run("flex"))
        VnaSessionRepository(session).append(row, steps, env["clock"].now)
        session.commit()
    env["stub"].drive()
    return state(env)


# 0258 (СТО ФРАК-002 п. 12.4.1): «Измерить заново» carries the controller's reason; a first measurement ignores it.
REMEASURE = "момент затяжки не соответствует"


def second_cable(env, male):
    """The free end of the cable of port 2, before the calibration: a side with matings keeps its connector."""
    with env["sessions"]() as session:
        registry = RfRepository(session)
        cable = registry.get(env["ids"]["cable2"])
        registry.save(env["ids"]["cable2"], replace(cable, interfaces=(cable.interfaces[0], port(male=male))))
        session.commit()


def straight(env):
    """The default СИ is вилка – розетка: to sit between the port cables without an adapter, the cable of port 2 must end
    in a вилка (22.12.2026: a side that does not mate its port is refused). `env` gives both cables a розетка, as the chain
    and own-assembly tests need them."""
    second_cable(env, True)


@pytest.fixture(autouse=True)
def straight_bench(request):
    """Most tests of this file measure that СИ directly on the cables; the own assemblies ask for the two sockets back. A
    module that imports `env` keeps them."""
    if "env" in request.fixturenames:
        straight(request.getfixturevalue("env"))


def measure(env, view, target=None, expect=200, reason=REMEASURE):
    target = target or dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    return post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": target, "reason": reason},
                expect)


def on_cables(view) -> dict:
    """What the window shows of a piece of a check that may be on the cables, and of which press; {} — it shows nothing."""
    return next((check["on_cables"] for check in view["session"]["checks"] if check["on_cables"]), {})


def taken_off(env, expect=200, view=None):
    """«Снято — к изделиям»: the operator has taken the piece of the check off the cables, and items are measured again. `view` — what his
    window has shown, when it is behind."""
    view = view or state(env)
    return post(env, session_path(view, "/check-piece/removed"), {"version": view["session"]["version"], "press": on_cables(view).get("press", "-")}, expect)


def weekly_ready(env) -> UUID:
    """A weekly check can be begun in this session: ВО.009, 3,5 мм розетка – розетка, is appointed and has a curve in force, taken
    at the connectors the stand has now, yesterday. How both come about — `test_vna_control_api`."""
    with env["sessions"]() as session:
        row, now, key = session.scalar(select(VnaSessionRow)), env["clock"].now - timedelta(days=1), uuid4()
        session.add(ProductionInstrumentRow(id=key, version=1, inventory_number="ВО.009", name="Переход коаксиальный ADP1A", instrument_type="Оснастка",
                                            kind="Принадлежность", status="Действует", serial_number="T-009"))
        session.flush()
        RfRepository(session).save(key, RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        faces = [plane.interface.label for plane in checks._session_planes(SimpleNamespace(session=session), row)]
        stored_curve(session, row, key, (env["ids"]["cable1"], env["ids"]["cable2"]), now, connectors=(faces[0], faces[1]),
                     content=env["stub"].sweep(row.snapshot["profile"]))
        session.commit()
    return key


def annul(env, kind, reason):
    """«Аннулировать…» in the VNA's card for its failed check of this kind. The bench is signed in as an administrator, and he only
    learns whom to ask; the same person made a superadministrator goes on in the sign-in he has."""
    with env["sessions"]() as session:
        failed = session.scalars(select(VnaCheckRow.id).where(VnaCheckRow.kind == kind, VnaCheckRow.passed.is_(False))).one()

    def press():
        return env["admin"].post(f"/api/production/instruments/{S2_INSTRUMENT}/vna-checks/{failed}/annulment",
                                 json={"reason": reason}, headers=_csrf(env["admin"]))
    refused = press()
    assert (refused.status_code, refused.json()["detail"]) == (403, ANNULS)
    with env["sessions"]() as session:
        session.execute(update(IdentityUserRow).where(IdentityUserRow.login == "admin").values(access_level="superadmin"))
        session.commit()
    done = press()
    assert done.status_code == 200, done.text


def retry(env, view, expect=200, **more):
    """«Повторить» as the screen presses it: with the object it has chosen — by default the very one the failure names."""
    failure = view["session"]["failure"] or {}
    chosen = {key: failure.get(key) for key in ("target", "capture", "check_id", "mode")}
    return post(env, session_path(view, "/retry"), {"version": view["session"]["version"], **chosen, **more}, expect)


def matings(env, instrument_id):
    with env["sessions"]() as session:
        return session.scalar(select(func.coalesce(func.sum(InstrumentMatingRow.delta), 0)).where(
            InstrumentMatingRow.instrument_id == instrument_id))


def test_target_list_reuses_rf_registry_and_excludes_vna_acm_and_non_rf(env):
    with env["sessions"]() as db:
        for number, name, details in (
            ("СИ.201", "Термометр", None),
            ("СИ.202", "Кабель", RfDetails((port(), port(male=False)))),
            ("СИ.203", "Комплект нагрузок", RfDetails(role="load_kit")),
            ("СИ.204", "Переход SMA розетка – SMA вилка", None),
            ("СИ.205", "Другой ВАЦ", RfDetails((port(), port()), "vna")),
        ):
            card_id = uuid4()
            db.add(ProductionInstrumentRow(id=card_id, version=1, inventory_number=number, name=name,
                                          instrument_type="Оснастка", kind="Принадлежность", status="Действует"))
            db.flush()
            if details:
                RfRepository(db).save(card_id, details)
        db.commit()
    response = env["admin"].get(URL + "/targets")
    assert response.status_code == 200, response.text
    rows = {row["number"]: row for row in response.json()["targets"]}
    assert {"СИ.035", "СИ.009", "СИ.003", "СИ.100", "СИ.101", "СИ.202", "СИ.203", "СИ.204"} <= rows.keys()
    assert not {"СИ.104", "СИ.201", "СИ.205"} & rows.keys()
    assert S2_INSTRUMENT not in {row["instrument_id"] for row in rows.values()}
    assert rows["СИ.035"] == dict(kind="instrument", instrument_id=str(env["ids"]["dut"]), number="СИ.035",
                                  name="Переход коаксиальный ADP1A 3,5 мм", serial_number="N8B035",
                                  interfaces_text="3,5 мм вилка – 3,5 мм розетка", last_measured_at=None,
                                  role="adapter", series="3.5mm")


# The list belongs to the bench: same right as the bench state (ОТК edit, the contract gate production_quality).
@pytest.mark.parametrize("permissions,status", [({"quality": "edit"}, 200), ({"quality": "view"}, 403), ({"production": "edit"}, 403), ({}, 403)])
def test_target_list_follows_the_bench_right(env, monkeypatch, permissions, status):
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Наблюдатель", department="ОТК"), email="viewer@example.test",
        roles=frozenset(), permissions=permissions))
    response = env["admin"].get(URL + "/targets")
    assert response.status_code == status, response.text


def test_target_list_uses_accepted_captures_and_imported_measurement_date(env):
    view = calibrate(env)
    measure(env, view)

    def rows():
        response = env["admin"].get(URL + "/targets")
        assert response.status_code == 200, response.text
        return {row["number"]: row for row in response.json()["targets"]}

    assert rows()["СИ.035"]["last_measured_at"] is None  # queued command is not a measurement
    env["stub"].drive()
    assert rows()["СИ.035"]["last_measured_at"][:10] == env["clock"].now.date().isoformat()
    with env["sessions"]() as db:
        for key, content in (("standard", touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j])),
                             ("cable1", b"invalid touchstone")):
            db.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=env["ids"][key], kind="Прочее",
                file_name="Замер ВАЦ S50180, 01.10.2026.s2p", content=content, uploaded_at=env["clock"].now,
                uploaded_by=db.scalar(select(VnaSessionRow.operator_id))))
        db.commit()
    listed = rows()
    assert listed["СИ.009"]["last_measured_at"] == "2026-10-01"  # not the later upload date
    assert listed["СИ.100"]["last_measured_at"] is None
    with env["sessions"]() as db:
        for day, content in (("01.09.2026", touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j])),
                             ("01.11.2026", b"invalid touchstone")):
            db.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=env["ids"]["standard"], kind="Прочее",
                file_name=f"Замер ВАЦ S50180, {day}.s2p", content=content, uploaded_at=env["clock"].now + timedelta(hours=1),
                uploaded_by=db.scalar(select(VnaSessionRow.operator_id))))
        db.commit()
    assert rows()["СИ.009"]["last_measured_at"] == "2026-10-01"


@pytest.mark.parametrize("valid", [True, False])
def test_target_list_bounds_history_parsing_and_body_loads(env, monkeypatch, valid):
    from app.workflows import vna_bench_api
    from app.modules.production.infrastructure import SqlAlchemyInstrumentFileRepository

    content = touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j]) if valid else b"invalid touchstone"
    with env["sessions"]() as db:
        for index in range(100):
            day = datetime(2026, 7, 1) + timedelta(days=index)
            db.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=env["ids"]["dut"], kind="Прочее",
                file_name=f"Замер ВАЦ S50180, {day:%d.%m.%Y}.s2p", content=content,
                uploaded_at=env["clock"].now + timedelta(seconds=100 - index),
                uploaded_by=db.scalar(select(IdentityUserRow.id))))
        db.commit()
    parsed, loaded = [], []
    parse, get = vna_bench_api.characterization, SqlAlchemyInstrumentFileRepository.get

    def tracked_parse(file):
        parsed.append(file.file_name)
        return parse(file)

    def tracked_get(self, instrument_id, file_id):
        loaded.append(file_id)
        return get(self, instrument_id, file_id)

    monkeypatch.setattr(vna_bench_api, "characterization", tracked_parse)
    monkeypatch.setattr(SqlAlchemyInstrumentFileRepository, "get", tracked_get)
    response = env["admin"].get(URL + "/targets")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["targets"] if row["number"] == "СИ.035")
    assert row["last_measured_at"] == ("2026-10-08" if valid else None)
    assert len(parsed) == len(loaded) == (1 if valid else 3)
    assert parsed[0] == "Замер ВАЦ S50180, 08.10.2026.s2p"


def test_target_list_imported_capture_uses_shop_day(env):
    # 23:30 UTC 31.10 — 00:30 01.11 по времени цеха (Берлин, зимой UTC+1)
    content = b"! captured=2026-10-31T23:30:00+00:00\n" + touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j])
    with env["sessions"]() as db:
        db.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=env["ids"]["dut"], kind="Прочее",
            file_name="Замер ВАЦ S50180.s2p", content=content, uploaded_at=env["clock"].now,
            uploaded_by=db.scalar(select(IdentityUserRow.id))))
        db.commit()
    response = env["admin"].get(URL + "/targets")
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["targets"] if row["number"] == "СИ.035")
    assert row["last_measured_at"] == "2026-11-01"


def test_calibration_journal_item_record_and_close(env):
    view = calibrate(env)
    with env["sessions"]() as session:
        journal = session.scalars(select(VnaCheckRow)).all()
        assert [(r.kind, r.passed, r.load_p1_vswr) for r in journal] == [("session", True, None)]
        row = session.scalar(select(VnaSessionRow))
        assert row.calibration_check_id == journal[0].id and row.purpose == "bench" and row.task_id is None
    assert matings(env, env["ids"]["acm"]) == 2 and matings(env, env["ids"]["cable1"]) == 1   # ECAL only, no LOAD
    plan = post(env, session_path(view, "/plan"), {"target": dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))})
    assert plan["refusal"] is None and plan["norm_vswr"] == 1.06 and plan["band_mhz"] == [1.0, 18000.0]
    assert plan["uncertainty"] and plan["screen_name"] == "ОТК — переход"
    view = measure(env, view)
    assert view["session"]["command"]["state"] == "queued"
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"] and item["connections_total"] == 1
    assert matings(env, env["ids"]["dut"]) == 2
    # Owner 04.12.2026: the final verdict writes the card at once and prints the label — no «Сохранить»; the printer
    # is off line here, the record stands and the screen says so.
    assert item["trace"] and item["recorded_at"] is not None
    assert item["recorded_to"] == "карточка СИ.035" and item["label_instrument_id"] == str(env["ids"]["dut"])
    assert item["label_status"] == "offline"
    assert item["label_message"] == "Принтер склада не на связи — этикетка не напечатана"
    # The screen re-plans with the item's own target after a reload; its display keys must not make it «HTTP 422».
    assert "ports" in item["target"]
    replan = post(env, session_path(view, "/plan"), {"target": item["target"]})
    assert replan["refusal"] is None and replan["norm_vswr"] == 1.06
    view = state(env)
    with env["sessions"]() as session:
        files = session.scalars(select(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])).all()
        assert len(files) == 1 and files[0].file_name.startswith("Замер ВАЦ S50180, АКМ, ")
        assert files[0].file_name.endswith(", СИ.035.s2p")
    again = post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    assert again["session"]["items"][0]["recorded_at"] == item["recorded_at"]   # idempotent: no second file
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])) == 1
    post(env, session_path(again, "/close"), {"version": again["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"] is None
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow.state)) == "recorded"


@pytest.mark.parametrize("dut_vswr,code", [(1.065, "pass"), (1.09, "fail")])
def test_one_connection_decides_an_adapter_by_norm_plus_u(env, dut_vswr, code):
    """Owner 04.12.2026 («убрать понятие на границе»): 1,065 is above the 1,06 norm but within its U — годен by the
    first connection; 1,09 is above norm + U — не годен. No repeat connections either way (СТО п. 13.3)."""
    view = calibrate(env)
    env["stub"].dut_vswr = dut_vswr
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == code and item["verdict"]["final"] and item["connections_total"] == 1
    assert [c["no"] for c in item["connections"]] == [1] and not item["verdict"].get("decision_needed")
    view = state(env)
    assert post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]},
                409)["detail"]["code"] == "stale"
    post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])) == 1
    assert matings(env, env["ids"]["dut"]) == 2


def _legacy_border_item(env):
    """A bench row stored «на границе» before 04.12.2026 (the old rule): not final then, so never recorded to the card
    nor printed — undo what the automatic record of the new rule did at the sweep."""
    with env["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).order_by(VnaBenchItemRow.created_at.desc())).first()
        row.verdict = "border"
        file_id, row.recorded_at, row.recorded_file_id = row.recorded_file_id, None, None
        row.result = {key: value for key, value in (row.result or {}).items() if key != "label"}
        session.flush()
        if file_id is not None:
            session.delete(session.get(ProductionInstrumentFileRow, file_id))
        session.commit()


def test_a_legacy_border_series_of_an_adapter_still_takes_three_connections(env):
    view = calibrate(env)
    env["stub"].dut_vswr = 1.065
    measure(env, view)
    env["stub"].drive()
    _legacy_border_item(env)
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "border" and not item["verdict"]["final"] and item["connections_total"] == 3
    assert item["recorded_at"] is None and item["label_status"] is None   # not final: nothing written, nothing printed
    view = state(env)
    assert post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]},
                409)["detail"]["code"] == "not_final"
    for _ in range(2):
        view = state(env)
        post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]})
        env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"]   # worst ≤ norm + U
    assert [c["no"] for c in item["connections"]] == [1, 2, 3]
    view = state(env)
    assert post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]},
                409)["detail"]["code"] == "stale"
    assert item["recorded_at"] is not None   # the third connection made it final: all three files written by itself
    count = select(func.count()).select_from(ProductionInstrumentFileRow).where(
        ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])
    with env["sessions"]() as session:
        assert session.scalar(count) == 3
    post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    with env["sessions"]() as session:
        assert session.scalar(count) == 3
    assert matings(env, env["ids"]["dut"]) == 6


def label_agent(env, online=True):
    with env["sessions"]() as session:
        agent = session.get(LabelAgentRow, 1)
        seen = env["clock"].now if online else env["clock"].now - timedelta(minutes=10)
        if agent is None:
            session.add(LabelAgentRow(id=1, last_seen=seen, host="Склад", printer="TSC"))
        else:
            agent.last_seen = seen
        session.commit()


def label_jobs(env):
    with env["sessions"]() as session:
        return session.scalars(select(LabelJobRow.id).where(LabelJobRow.kind == "instrument")).all()


def test_final_instrument_verdict_prints_its_new_label_once(env):
    """Owner 04.12.2026: the label prints by itself after the record — once; «Напечатать ещё раз» queues it again."""
    label_agent(env)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    # In the queue is not «напечатана»: the card says so only after the agent's word.
    assert item["recorded_at"] is not None and item["label_status"] == "waiting"
    assert item["label_message"] == "Этикетка в очереди принтера"
    jobs = label_jobs(env)
    assert len(jobs) == 1
    finish_label_jobs(env, "printed")
    printed = state(env)["session"]["items"][0]
    assert (printed["label_status"], printed["label_message"]) == ("queued", "Этикетка напечатана")
    with env["sessions"]() as session:
        stored = session.scalar(select(VnaBenchItemRow)).result["label"]
        assert stored["job_ids"] == [str(jobs[0])]
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    assert len(label_jobs(env)) == 1   # recording again prints nothing
    view = post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]})
    assert view["session"]["items"][0]["label_status"] == "waiting" and len(label_jobs(env)) == 2


def finish_label_jobs(env, status, error=None):
    with env["sessions"]() as session:
        for job in session.scalars(select(LabelJobRow)):
            job.status, job.taken_at, job.finished_at, job.error = status, env["clock"].now, env["clock"].now, error
        session.commit()


def test_printer_off_line_keeps_the_label_waiting_in_the_queue_once(env):
    """22.12.2026: a registered but silent printer gets the label later — queued, no refusal, never doubled."""
    label_agent(env, online=False)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["recorded_at"] is not None and item["label_status"] == "waiting"
    assert item["label_message"] == "Этикетка в очереди — напечатается, когда принтер выйдет на связь"
    jobs = label_jobs(env)
    assert len(jobs) == 1
    view = state(env)
    view = post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]})
    again = view["session"]["items"][0]
    assert again["label_status"] == "waiting" and label_jobs(env) == jobs
    assert again["label_message"] == "Этикетка уже в очереди — напечатается, когда принтер выйдет на связь"
    finish_label_jobs(env, "printed")
    item = state(env)["session"]["items"][0]
    assert (item["label_status"], item["label_message"]) == ("queued", "Этикетка напечатана")
    label_agent(env)
    view = state(env)
    view = post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]})
    again = view["session"]["items"][0]
    assert (again["label_status"], again["label_message"]) == ("waiting", "Этикетка в очереди принтера")
    assert len(label_jobs(env)) == 2


def label_press(env, item, expect=200):
    view = state(env)
    return post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]}, expect)


def test_a_press_while_the_label_prints_is_refused(env):
    label_agent(env)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    with env["sessions"]() as session:
        job = session.scalar(select(LabelJobRow))
        job.status, job.taken_at, job.lease_until = "taken", env["clock"].now, env["clock"].now + timedelta(minutes=2)
        session.commit()
    detail = label_press(env, item, expect=409)["detail"]
    assert (detail["code"], detail["message"]) == ("label_printing", "Этикетка уже печатается — подождите минуту")
    assert len(label_jobs(env)) == 1 and state(env)["session"]["items"][0]["label_status"] == "waiting"


def test_a_label_waiting_over_twelve_hours_says_it_is_outdated(env):
    label_agent(env, online=False)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    with env["sessions"]() as session:   # queued 12 hours and a minute ago
        early = env["clock"].now - timedelta(hours=12, minutes=1)
        session.scalar(select(LabelJobRow)).created_at = early
        row = session.scalar(select(VnaBenchItemRow))
        row.result = {**row.result, "label": {**row.result["label"], "at": as_utc(early).isoformat()}}
        session.commit()
    outdated = ("failed", "Этикетка не напечатана: устарела — напечатайте заново")
    item = state(env)["session"]["items"][0]
    assert (item["label_status"], item["label_message"]) == outdated
    with env["sessions"]() as session:   # the agent is back: its claim deletes the job
        session.execute(delete(LabelJobRow))
        session.commit()
    item = state(env)["session"]["items"][0]
    assert (item["label_status"], item["label_message"]) == outdated


def test_the_card_of_a_replaced_label_never_says_printed(env, monkeypatch):
    """Review #1583: run 1's label waited, run 2 replaced it — printing run 2's label is not run 1's «напечатана»."""
    import app.workflows.instrument_labels as labels
    label_agent(env, online=False)
    view = calibrate(env)
    monkeypatch.setattr(labels, "tspl_job", lambda *args: b"PASS")
    measure(env, view)
    env["stub"].drive()
    monkeypatch.setattr(labels, "tspl_job", lambda *args: b"FAIL")
    measure(env, state(env))
    env["stub"].drive()
    assert len(label_jobs(env)) == 1
    finish_label_jobs(env, "printed")
    first, second = state(env)["session"]["items"]
    assert (second["label_status"], second["label_message"]) == ("queued", "Этикетка напечатана")
    assert first["label_status"] == "failed"
    assert first["label_message"] == "Этикетка не напечатана: снята с очереди — по СИ был новый замер или новая печать"


@pytest.mark.parametrize("broken", ["_record_series", "queue_instrument_labels_in"])
def test_an_earlier_verdict_leaves_the_queue_when_the_new_one_is_not_recorded_or_drawn(env, monkeypatch, broken):
    """Review #1583: ГОДЕН waits for the printer, the СИ is measured again and its record (or label) fails."""
    import app.workflows.vna_bench_api as bench_api

    def fail(*_args, **_kwargs):
        raise ValueError("сбой")
    label_agent(env, online=False)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    assert len(label_jobs(env)) == 1
    monkeypatch.setattr(bench_api, broken, fail)
    measure(env, state(env))
    env["stub"].drive()
    first, second = state(env)["session"]["items"]
    assert label_jobs(env) == []
    assert second["label_status"] == ("record_failed" if broken == "_record_series" else "failed")
    assert first["label_status"] == "failed" and "снята с очереди" in first["label_message"]


def test_heartbeat_later_than_the_request_is_a_printer_on_line(env):
    """22.12.2026 10:09: the agent polled while the server judged and recorded the sweep, so its heartbeat was later
    than the request's `now` — read as «не на связи», with the printer alive."""
    label_agent(env)
    with env["sessions"]() as session:
        session.get(LabelAgentRow, 1).last_seen = env["clock"].now + timedelta(seconds=5)
        session.commit()
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["label_message"] == "Этикетка в очереди принтера" and len(label_jobs(env)) == 1


def test_a_label_the_printer_refused_says_why(env):
    label_agent(env)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    finish_label_jobs(env, "failed", "Принтер TSC: нет бумаги")
    item = state(env)["session"]["items"][0]
    assert item["label_status"] == "failed"
    assert item["label_message"] == "Этикетка не напечатана: Принтер TSC: нет бумаги"


def test_failed_label_render_keeps_the_record(env, monkeypatch):
    import app.workflows.vna_bench_api as bench_api

    def broken(*_args, **_kwargs):
        raise ValueError("код не помещается")
    monkeypatch.setattr(bench_api, "queue_instrument_labels_in", broken)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["recorded_at"] is not None and item["label_status"] == "failed"
    assert item["label_message"] == "Этикетка не напечатана: код не помещается"


@pytest.mark.parametrize("marked", [True, False])
def test_a_recorded_pass_never_moves_the_reference_curve(env, marked):
    """СТО ФРАК-002 изм. 3, 14.4.2: no other measurement of the control adapter changes its reference curve — a VNA that has
    drifted would become its own reference. Until 22.12.2026 a good one took the mark to itself («эталон выбирается сам»)."""
    old = uuid4()
    with env["sessions"]() as db:
        db.add(ProductionInstrumentFileRow(id=old, instrument_id=env["ids"]["dut"], kind="Прочее",
            file_name="Замер ВАЦ S50180, АКМ, 01.10.2026, СИ.035.s2p", content=touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j]),
            uploaded_at=env["clock"].now - timedelta(days=60), uploaded_by=db.scalar(select(IdentityUserRow.id)),
            is_reference=marked))
        db.commit()
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass"
    assert item["recorded_at"] is not None   # the bench records the final verdict by itself
    with env["sessions"]() as db:
        marks = dict(db.execute(select(ProductionInstrumentFileRow.id, ProductionInstrumentFileRow.is_reference).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])).all())
        recorded = db.scalar(select(VnaBenchItemRow.recorded_file_id))
        events = db.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.instrument_reference_curve_set")).all()
    assert marks == {old: marked, recorded: False} and events == []


def test_refusals_before_and_during_items(env):
    view = post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    assert measure(env, view, expect=409)["detail"]["code"] == "calibration_expired"
    for dropped in ("confidence", "load_port1", "load_port2"):   # dropped by the owner on 26.11.2026
        post(env, session_path(view, f"/steps/{dropped}"), {"version": view["session"]["version"]}, 422)
    assert post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"] - 1},
                409)["detail"]["code"] == "stale"
    view = calibrate_from_waiting(env, view)
    # ±1 °C (11.5): a sweep 1,2 °C warmer is not accepted and the calibration is gone.
    env["stub"].temps = {"vna_c": [31.2, 30.5], "acm_c": 29.8}
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert not view["calibration"]["valid"]
    assert view["session"]["items"][0]["refusal"]["code"] == "temperature_drift"
    assert measure(env, view, expect=409)["detail"]["code"] == "calibration_expired"


def calibrate_from_waiting(env, view):
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return assert_calibrated(env, state(env))


def test_calibration_expires_after_four_hours_and_recalibrates_in_the_same_session(env):
    view = calibrate(env)
    env["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(env["agent"])   # the agent keeps reporting; only the calibration aged
    view = state(env)
    assert not view["calibration"]["valid"] and "4 часов" in view["calibration"]["reason"]
    assert measure(env, view, expect=409)["detail"]["code"] == "calibration_expired"
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert_calibrated(env, state(env))


@pytest.mark.parametrize("change, code", [({"lost_correction": ("S21",)}, "correction_lost"),
                                          ({"acm_serial": "OTHER"}, "acm_missing")])
def test_the_acm_calibration_is_not_accepted_when_the_reading_after_it_refuses(env, change, code):
    """The only evidence now is the device reading after save_calibration: «Кор» lost, or another ACM connected."""
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    for name, value in change.items():
        setattr(env["stub"], name, value)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["steps"][0]["status"] == "failed" and not view["calibration"]["valid"]
    assert view["session"]["steps"][0]["refusal"]["code"] == code
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaCheckRow)) == 0


def test_refused_calibration_reading_and_acm_change_and_failed_control_stop_work(env):
    # The reading after the ACM calibration has no ACM temperature: the calibration is not accepted, nothing journaled.
    env["stub"].temps = {"vna_c": [30.0, 30.5], "acm_c": None}
    view = post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["steps"][0]["status"] == "failed" and not view["calibration"]["valid"]
    assert view["session"]["steps"][0]["refusal"]["code"] == "temperature_unknown"
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(VnaCheckRow)) == 0
    env["stub"].temps = dict(TEMPS)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = assert_calibrated(env, state(env))
    # Owner 01.12.2026: after the calibration the ACM is unplugged (USB and RF) and the item connected — the calibration
    # stays valid (4 h, VNA temperature, profile) and the item is measured; another ACM later changes nothing either.
    for serial in (None, "OTHER"):
        env["stub"].acm_serial = serial
        env["stub"].temps = {**TEMPS, "acm_c": None if serial is None else TEMPS["acm_c"]}
        view = state(env)
        measure(env, view)
        env["stub"].drive()
        view = state(env)
        assert view["calibration"]["valid"] and not view["session"]["error"], view["session"]
        assert view["session"]["items"][-1]["verdict"]["code"] == "pass"
        assert [d["status"] for d in view["due"]] == ["due", "due"]   # no weekly or monthly record at all warns, never stops
    env["stub"].acm_serial, env["stub"].temps = ACM_SERIAL, dict(TEMPS)
    with env["sessions"]() as session:
        curve = stored_curve(session, session.get(VnaSessionRow, UUID(view["session"]["id"])), env["ids"]["standard"],
                             (env["ids"]["cable1"], env["ids"]["cable2"]), env["clock"].now)
        session.add(VnaCheckRow(id=uuid4(), instrument_id=UUID(S2_INSTRUMENT), kind="control_standard", passed=False,
                                performed_at=env["clock"].now, recorded_at=env["clock"].now, source="weekly-failed",
                                payload_hash="b" * 64, operator="", actor="", calibration_id="", acm_serial="", profile="",
                                standard_inventory="СИ.009", reference="", reference_id=curve, vswr_dev=0.05,
                                vswr_limit=0.02, s21_dev_db=0.01, s21_limit_db=0.1, note=""))
        session.commit()
    assert measure(env, view, expect=409)["detail"]["code"] == "control_failed"
    assert state(env)["due"][0] == {**state(env)["due"][0], "kind": "weekly", "status": "failed"}
    annul(env, "control_standard", "переход был не затянут")   # the failed row stays in the journal and stops nothing any more
    view = state(env)
    assert (view["due"][0]["status"], view["due"][0]["annulled"]) == ("due", True)
    measure(env, view)


def test_agent_without_protocol_2_ops_cannot_open_a_bench_session(env):
    control_heartbeat(env["agent"], protocol=1)
    assert post(env, "/sessions", expect=409)["detail"]["code"] == "agent_old"
    control_heartbeat(env["agent"], ops=OPS[:3])
    assert post(env, "/sessions", expect=409)["detail"]["code"] == "agent_old"
    assert state(env)["device"]["refusal"]["code"] == "agent_old"


@pytest.mark.parametrize("message,code", [
    ("Подключённый ВАЦ с нужным серийным номером не найден", "vna_not_connected"),
    ("Агент на закреплённом ПК не отвечает", "agent_offline"),
    ("Агент не поддерживает актуальный протокол vna_control версии 1 или 2", "agent_old"),
    ("Метод калибровки не подтверждён агентом на этом ПК", "agent_capability_missing"),
    ("ВАЦ не закреплён за этим ПК", "station_setup"),
    ("Привязка ВАЦ изменилась", "conflict"),
    ("Серийный номер ВАЦ изменился", "serial_changed"),
    ("ВАЦ занят", "device_busy"),
    ("Неизвестная причина", "refused"),
])
def test_station_refusal_codes(message, code):
    assert _agent_code(message) == code


def test_online_agent_without_control_advertisement_is_not_offline(env):
    with env["sessions"]() as db:
        db.delete(db.get(VnaControlRow, ("pc-1", SERIAL)))
        db.commit()
    device = state(env)["device"]
    assert device["agent_online"] is True
    assert device["vna_online"] is True
    assert device["refusal"]["code"] == "agent_old"


@pytest.mark.parametrize("online", [True, False])
def test_agent_and_vna_presence_are_separate(env, online):
    with env["sessions"]() as db:
        db.get(DeviceRow, ("pc-1", "s2vna", SERIAL)).present = False
        db.delete(db.get(VnaControlRow, ("pc-1", SERIAL)))
        if not online:
            db.get(ScanAgentRow, "pc-1").last_seen = env["clock"].now - timedelta(minutes=4)
        db.commit()
    device = state(env)["device"]
    assert device["agent_online"] is online
    assert device["vna_online"] is False
    assert device["serial"] is None and device["s2vna_ready"] is None
    assert device["refusal"]["code"] == ("vna_not_connected" if online else "agent_offline")
    if online:
        assert "Включите ВАЦ, подключите USB и запустите S2VNA" in device["refusal"]["message"]
    assert post(env, "/sessions", expect=409)["detail"]["code"] == device["refusal"]["code"]


@pytest.mark.parametrize("present,target_live,age", [(False, True, 1440), (True, True, 0), (True, False, 0), (True, True, 4)])
@pytest.mark.parametrize("owner_reported", [True, False])
def test_last_seen_elsewhere_and_explicit_transfer_offer(env, present, target_live, age, owner_reported):
    now = env["clock"].now
    with env["sessions"]() as db:
        old = db.get(DeviceRow, ("pc-1", "s2vna", SERIAL))
        old.present, old.last_seen = False, now - timedelta(days=3)
        if not owner_reported:
            db.delete(old)
        db.add(ScanAgentRow(machine_id="pc-2", pc_name="DESKTOP-PTA57QF", version="2.12.0",
                            first_seen=now, last_seen=now if target_live else now - timedelta(minutes=4)))
        db.add(DeviceRow(machine_id="pc-2", kind="s2vna", device_id=SERIAL, name=NAME, present=present,
                         last_seen=now - timedelta(minutes=age)))
        db.commit()
    device = state(env)["device"]
    assert device["bound_pc"] == device["pc_name"] == "ОТК-ВАЦ"
    assert device["last_seen_pc"] == "DESKTOP-PTA57QF"
    assert datetime.fromisoformat(device["last_seen_at"]) == now - timedelta(minutes=age)
    assert "DESKTOP-PTA57QF" in device["refusal"]["message"]
    if present and target_live and age <= 3:
        assert device["transfer"]["owner_id"] == "pc-1"
        assert device["transfer"]["serial"] == SERIAL
        assert [a["id"] for a in device["transfer"]["agents"]] == ["pc-2"]
        response = env["admin"].post("/api/stock/vna/jobs/transfer", headers=_csrf(env["admin"]),
                    json=dict(instrument_id=S2_INSTRUMENT, serial=SERIAL, owner_id="pc-1", agent_id="pc-2"))
        assert response.status_code == 200, response.text
        assert state(env)["device"]["bound_pc"] == "DESKTOP-PTA57QF"
        with env["sessions"]() as db:
            assert db.scalar(select(func.count()).select_from(AuditEventRow).where(
                AuditEventRow.event_type == "warehouse.vna_transferred")) == 1
    else:
        assert device["transfer"] is None
        with env["sessions"]() as db:
            assert db.get(VnaBindingRow, SERIAL).machine_id == "pc-1"


def test_transfer_offer_is_admin_only_and_current_presence_is_rechecked(env, monkeypatch):
    now = env["clock"].now
    with env["sessions"]() as db:
        old = db.get(DeviceRow, ("pc-1", "s2vna", SERIAL))
        old.present, old.last_seen = False, now - timedelta(days=1)
        db.add(ScanAgentRow(machine_id="pc-2", pc_name="Другой ПК", version="2.12.0", first_seen=now, last_seen=now))
        db.add(DeviceRow(machine_id="pc-2", kind="s2vna", device_id=SERIAL, name=NAME, present=True, last_seen=now))
        db.commit()
    assert state(env)["device"]["transfer"]
    body = dict(instrument_id=S2_INSTRUMENT, serial=SERIAL, owner_id="pc-1", agent_id="pc-2")
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
            actor=Actor(id=uuid4(), name="Контролёр", department="ОТК"), email="qc@example.test",
            roles=frozenset({"qc"}), permissions={"quality": "edit"}))
        assert state(env)["device"]["transfer"] is None
        assert env["admin"].post("/api/stock/vna/jobs/transfer", json=body,
                                 headers=_csrf(env["admin"])).status_code == 403
    with env["sessions"]() as db:
        db.get(DeviceRow, ("pc-2", "s2vna", SERIAL)).present = False
        db.commit()
    response = env["admin"].post("/api/stock/vna/jobs/transfer", json=body, headers=_csrf(env["admin"]))
    assert response.status_code == 409, response.text
    with env["sessions"]() as db:
        assert db.get(VnaBindingRow, SERIAL).machine_id == "pc-1"


def test_old_session_readiness_is_not_live_after_unplugging(env):
    post(env, "/sessions")
    env["stub"].drive()
    assert state(env)["device"]["s2vna_ready"] is True
    with env["sessions"]() as db:
        db.get(DeviceRow, ("pc-1", "s2vna", SERIAL)).present = False
        db.commit()
    view = state(env)["device"]
    assert view["vna_online"] is False
    assert view["s2vna_ready"] is None
    assert view["refusal"]["code"] == "vna_not_connected"


def test_transfer_cannot_strand_a_calibrated_session_on_the_old_pc(env):
    calibrated = calibrate(env)
    now = env["clock"].now
    with env["sessions"]() as db:
        old = db.get(DeviceRow, ("pc-1", "s2vna", SERIAL))
        old.present, old.last_seen = False, now - timedelta(minutes=1)
        db.add(ScanAgentRow(machine_id="pc-2", pc_name="Другой ПК", version="2.12.0", first_seen=now, last_seen=now))
        db.add(DeviceRow(machine_id="pc-2", kind="s2vna", device_id=SERIAL, name=NAME, present=True, last_seen=now))
        db.commit()
    device = state(env)["device"]
    assert device["transfer"] is None
    assert "завершите сеанс" in device["transfer_blocked_reason"]
    response = env["admin"].post("/api/stock/vna/jobs/transfer", headers=_csrf(env["admin"]),
                json=dict(instrument_id=S2_INSTRUMENT, serial=SERIAL, owner_id="pc-1", agent_id="pc-2"))
    assert response.status_code == 409 and "завершите сеанс" in response.text
    with env["sessions"]() as db:
        assert db.get(VnaBindingRow, SERIAL).machine_id == "pc-1"
        row = db.get(VnaSessionRow, UUID(calibrated["session"]["id"]))
        assert row.machine_id == "pc-1" and row.state == "ready"
        assert db.scalar(select(func.count()).select_from(AuditEventRow).where(
            AuditEventRow.event_type == "warehouse.vna_transferred")) == 0


def test_identical_receipt_is_acknowledged_once_and_different_one_conflicts(env):
    post(env, "/sessions")
    stub = env["stub"]
    command = stub.poll()
    payload = stub.answer(command)
    assert stub.send(command, payload).status_code == 200
    before = state(env)["session"]["version"]
    assert stub.send(command, payload).status_code == 200
    assert state(env)["session"]["version"] == before
    assert stub.send(command, stub.answer(command)).status_code == 409   # another backup id is another receipt


def test_a_measurement_is_accepted_right_after_the_acm_calibration(env):
    """Owner, 26.11.2026: no confidence test and no LOAD after the ACM — «Измерить» works at once."""
    view = calibrate(env)
    with env["sessions"]() as session:
        ops = [s["op"] for s in session.get(VnaSessionRow, UUID(view["session"]["id"])).steps]
        assert ops[-4:] == ["begin_calibration", "acm_calibrate", "save_calibration", "device_status"]
        assert session.scalar(select(func.count()).select_from(VnaCommandRow).where(
            VnaCommandRow.op.in_(("acm_confidence", "capture")))) == 0
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"]
    with env["sessions"]() as session:
        result = session.scalar(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "instrument")).result
        assert result["calibration"]["load_check"] == "not_required"


def old_calibration_steps(snapshot):
    """The calibration as the code before 26.11.2026 built it: the confidence test and LOAD on each port after the ACM."""
    profile = Profile.model_validate(snapshot["profile"])
    head = bench.calibration_steps(snapshot)[:3]
    calibration = head[0]["item"]
    load_screen = bench.fit_screen(bench_screen("load_check"), profile)
    loads = bench.run("load", calibration_run=calibration["run_id"])
    return [*head, bench.step("acm_confidence", dict(profile=profile, module_serial=snapshot["acm"]["serial"]),
                              item=calibration),
            bench.screen_step(load_screen, calibration),
            bench.capture_step(profile, screen_hash(load_screen), "LOAD порт 1", bench.connection(loads, "port1")),
            bench.capture_step(profile, screen_hash(load_screen), "LOAD порт 2", bench.connection(loads, "port2"))]


def confirm_directly(env):
    """What a click confirmed before 26.11.2026 (the LOAD steps are no longer an endpoint key)."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state.in_(("awaiting_standard", "awaiting_dut"))))
        VnaSessionRepository(session).act(row, "confirm", row.version, row.step, env["clock"].now)
        session.commit()
    env["stub"].drive()


def open_old_session(env):
    """A session opened before the change: its calibration still holds the confidence test and both LOAD steps."""
    view = post(env, "/sessions")
    env["stub"].drive()
    with env["sessions"]() as session:
        row = session.get(VnaSessionRow, UUID(view["session"]["id"]))
        # 01.12.2026: a new session holds no calibration until the click; the old one queued it at opening.
        assert [s["op"] for s in row.steps] == ["prepare", "apply_profile"] and row.state == "ready"
        VnaSessionRepository(session).append(row, old_calibration_steps(row.snapshot), env["clock"].now)
        session.commit()
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return state(env)


def test_an_old_format_session_renders_and_may_finish_its_old_steps(env):
    view = open_old_session(env)
    steps = view["session"]["steps"]
    assert [(s["key"], s["status"]) for s in steps] == [("calibration", "passed"), ("confidence", "passed"),
                                                        ("load_port1", "pending"), ("load_port2", "pending")]
    assert steps[1]["result_text"].startswith("передача ") and not view["calibration"]["valid"]
    for _ in range(2):   # a LOAD already confirmed before the release is still judged as it was
        confirm_directly(env)
    view = state(env)
    assert [s["status"] for s in view["session"]["steps"]] == ["passed"] * 4 and view["calibration"]["valid"]
    with env["sessions"]() as session:
        check = session.scalar(select(VnaCheckRow))
        assert (check.passed, check.confidence_passed, check.load_p1_vswr is not None) == (True, True, True)
    measure(env, view)
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    # The next calibration of the same session follows the new flow.
    env["clock"].now += timedelta(hours=4, minutes=1)
    control_heartbeat(env["agent"])
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert_calibrated(env, state(env))


def test_an_exceedance_of_an_old_check_is_never_written_as_within(env):
    """23.12.2026: «передача 0,424 дБ ≤ 0,1» stood beside «не годен»."""
    env["stub"].confidence_offset = 0.05
    step = open_old_session(env)["session"]["steps"][1]
    assert (step["status"], step["result_text"]) == ("failed", "передача 0,424 дБ > 0,1; отражение 0,424 дБ > 0,4/0,5")
    env["stub"].confidence_offset = 0.0
    post(env, session_path(state(env), "/steps/calibration"), {"version": state(env)["session"]["version"]})
    env["stub"].drive()
    start_old_flex(env)
    check = state(env)["session"]["checks"][0]
    for connected in (("kit", KIT[0]), ("load",)):   # an open in the place of the load of port 1
        env["stub"].connected = connected
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        env["stub"].drive()
    wrong, right = state(env)["session"]["checks"][0]["phases"][:2]
    assert (wrong["status"], right["status"]) == ("failed", "passed")
    assert wrong["result_text"].endswith(" > 1,06") and right["result_text"].endswith(" ≤ 1,06")


def test_an_old_session_waiting_for_load_calibrates_anew_on_click(env):
    view = open_old_session(env)
    assert view["session"]["steps"][2]["status"] == "pending"
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = assert_calibrated(env, state(env))
    with env["sessions"]() as session:
        ops = [s["op"] for s in session.get(VnaSessionRow, UUID(view["session"]["id"])).steps]
        assert "capture" not in ops   # the waiting LOAD steps were dropped, never sent to the agent


def test_flex_is_neither_due_nor_started(env):
    view = calibrate(env)
    assert [d["kind"] for d in view["due"]] == ["weekly", "monthly"]
    refused = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "flex"}, 422)
    assert refused["detail"]["message"].startswith("Шевеление кабелей отменено владельцем")
    assert state(env)["session"]["checks"] == []


def test_old_flex_weekly_and_monthly_checks_write_the_journal(env):
    view = calibrate(env)
    stub = env["stub"]
    start_old_flex(env)
    check = state(env)["session"]["checks"][0]
    assert [p["key"] for p in check["phases"]] == ["load_p1", "load_p2", "thru_memory", "thru_flex"]
    for connected in (("load",), ("load",), ("thru",), ("thru",)):
        stub.connected = connected
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
    check = state(env)["session"]["checks"][0]
    assert check["status"] == "passed", check
    # Weekly: the control adapter against its curve in force, on the same grid.
    stub.connected = None
    weekly_ready(env)
    view = state(env)
    view = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly"})
    stub.drive()
    check = state(env)["session"]["checks"][1]
    view = state(env)
    post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
    stub.drive()
    check = state(env)["session"]["checks"][1]
    assert (check["status"], check["result_text"]) == ("passed", "КСВН 0 при U 0,0156; S21 0 дБ при U 0,1 дБ")
    # Monthly: 6650F27 read from S2VNA, each standard three times.
    control_heartbeat(env["agent"], version=KIT_AGENT)
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    stub.drive()
    check = state(env)["session"]["checks"][2]
    assert len(check["phases"]) == 21
    for phase in check["phases"]:
        kind = phase["key"].split("_")[0].upper()
        stub.connected = ("kit", next(s for s in KIT if s["type"] == kind))
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
    check = state(env)["session"]["checks"][2]
    assert check["status"] == "passed", check
    with env["sessions"]() as session:
        kinds = [(r.kind, r.passed) for r in session.scalars(select(VnaCheckRow).order_by(VnaCheckRow.recorded_at))]
        # The first of the monthly rows is of the fixture, a day older: what the curve in force rests on.
        assert kinds == [("kit_standards", True), ("session", True), ("flex", True), ("control_standard", True), ("kit_standards", True)]
        assert session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(
            VnaBenchItemRow.kind == "kit_standards")) == 21
    assert [(d["kind"], d["status"]) for d in state(env)["due"]] == [("weekly", "ok"), ("monthly", "ok")]


def test_abort_returns_the_device_and_frees_the_lease(env):
    view = calibrate(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert state(env)["session"] is None
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow.state)) == "aborted"
    assert post(env, "/sessions")["session"]["status"] == "open"


def _claimed_and_lost(env):
    """A measurement command the agent claimed and never answered, past its lost-answer fence."""
    view = measure(env, calibrate(env))
    command = env["stub"].poll()
    assert command is not None and command["session_id"] == view["session"]["id"]
    env["clock"].now += timedelta(minutes=30)
    return view, command


def test_state_poll_turns_a_lost_claimed_command_into_recovery(env):
    view, command = _claimed_and_lost(env)
    after = state(env)
    assert after["session"]["id"] == view["session"]["id"] and after["session"]["state"] == "recovery_required"
    assert "ВАЦ не ответил вовремя" in after["session"]["error"] and after["session"]["can_retry"] is True
    with env["sessions"]() as session:
        assert session.get(VnaCommandRow, UUID(command["id"])).status == "uncertain"


def test_a_lost_command_of_a_session_that_moved_on_still_ends_in_recovery(env):
    """The session's version changed after the claim: expiry used to refuse it for good (409 on every poll, abort and
    close), so the session never reached recovery. Now the lost command becomes uncertain and the session recovers."""
    view, command = _claimed_and_lost(env)
    with env["sessions"]() as session:
        row = session.get(VnaSessionRow, UUID(view["session"]["id"]))
        row.version += 1
        session.commit()
    after = state(env)
    assert after["session"]["id"] == view["session"]["id"] and after["session"]["state"] == "recovery_required"
    with env["sessions"]() as session:
        assert session.get(VnaCommandRow, UUID(command["id"])).status == "uncertain"
    post(env, session_path(after, "/abort"), {"version": after["session"]["version"], "drop_calibration": True})   # the way out is open


def test_state_poll_survives_a_busy_lock_during_expiry(env, monkeypatch):
    """The writer could not take the lock: the poll still shows the read-only state; the next poll retries."""
    from app.modules.production.resource_claims import ResourcesBusy
    from app.workflows import vna_bench_api

    view, command = _claimed_and_lost(env)

    def busy(*_args, **_kwargs):
        raise ResourcesBusy("занято")

    with monkeypatch.context() as patch:
        patch.setattr(vna_bench_api, "_expire", busy)
        after = state(env)
        assert after["session"]["id"] == view["session"]["id"] and after["session"]["state"] != "recovery_required"
        state(env)
    with env["sessions"]() as session:
        assert session.get(VnaCommandRow, UUID(command["id"])).status == "claimed"
    assert state(env)["session"]["state"] == "recovery_required"


def _stuck(env, view, operator_id=None):
    with env["sessions"]() as session:
        row = session.get(VnaSessionRow, UUID(view["session"]["id"]))
        row.state, row.error = "recovery_required", "Ответ ВАЦ потерян; требуется остановка и восстановление"
        if operator_id is not None:
            row.operator_id = operator_id
        session.commit()
    return state(env)


def _events(env, event_type):
    with env["sessions"]() as db:
        return db.scalar(select(func.count()).select_from(AuditEventRow).where(AuditEventRow.event_type == event_type))


def test_a_failing_restore_is_closed_without_restoring_by_an_admin(env):
    """26.11 СИ.002: restore failed its readback, the session fell back to recovery_required and «Восстановить»
    would loop. The admin closes it without loading the backup; the agent releases the VNA, the bench is free."""
    view = _stuck(env, calibrate(env))
    assert view["session"]["can_release_unrestored"] is True
    env["stub"].errors["restore"] = "ВАЦ: проверка чтением не совпала: восстановленное состояние и назначения набора"
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and "проверка чтением" in view["session"]["error"]
    post(env, session_path(view, "/release-unrestored"), {"version": view["session"]["version"]})
    with env["sessions"]() as session:
        command = session.scalars(select(VnaCommandRow).where(VnaCommandRow.status == "pending")).one()
        assert (command.op, command.args["screen_hash"]) == ("release", None)
    # Until the agent takes it (offline PC), the card shows the queued closing — not a silent dead end.
    view = state(env)
    assert view["session"]["state"] == "releasing" and view["session"]["command"]["label"] == "закрытие сеанса"
    assert view["session"]["command"]["state"] == "queued"
    env["stub"].drive()   # the stub refuses, like the agent, anything Assert-VnaLease would refuse
    assert state(env)["session"] is None
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow.state)) == "aborted"
    assert _events(env, "production.vna_bench_closed_unrestored") == 1
    assert post(env, "/sessions")["session"]["status"] == "open"


def test_the_lease_rule_is_read_from_the_agent():
    refused, aborting_ops = agent_lease_rule()
    assert {"aborted", "recorded", "failed", "recovery_required"} <= refused and aborting_ops == {"abort", "restore"}


def test_only_an_admin_closes_without_restoring_and_only_a_stuck_session(env, monkeypatch):
    view = calibrate(env)
    refused = post(env, session_path(view, "/release-unrestored"), {"version": view["session"]["version"]}, expect=409)
    assert refused["detail"]["code"] == "stale"
    view = _stuck(env, view)
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
            actor=Actor(id=uuid4(), name="Контролёр", department="ОТК"), email="qc@example.test",
            roles=frozenset({"qc"}), permissions={"quality": "edit"}))
        # Someone else's session is invisible to a controller: neither recovery nor the escape.
        for tail in ("/abort", "/release-unrestored"):
            assert env["admin"].post(URL + session_path(view, tail), json={"version": view["session"]["version"]},
                                     headers=_csrf(env["admin"])).status_code == 404
    assert _events(env, "production.vna_bench_closed_unrestored") == 0


def test_an_admin_recovers_someone_elses_stuck_session_once(env):
    """The opener is away: an administrator recovers the session (journaled); a double click is refused as stale."""
    view = _stuck(env, calibrate(env), operator_id=uuid4())
    assert view["session"]["owned"] is False and view["session"]["can_recover"] is True
    version = view["session"]["version"]
    post(env, session_path(view, "/abort"), {"version": version, "drop_calibration": True})
    refused = post(env, session_path(view, "/abort"), {"version": version, "drop_calibration": True}, expect=409)
    assert refused["detail"]["code"] == "stale"
    assert _events(env, "production.vna_bench_session_stopped_by_admin") == 1
    env["stub"].drive()
    assert state(env)["session"] is None


# ---- «Закрыть без ВАЦ» (04.12.2026): a stopped session whose VNA is gone --------------------------------------------

def _vna_gone(env, *, minutes=11, version="2.15.0"):
    """The VNA is unplugged on the session's PC for `minutes`; the agent there keeps reporting (with `version`)."""
    data = dict(machine_id="pc-1", pc_name="ОТК-ВАЦ", version=version)
    assert TestClient(app).post(HEARTBEAT, json=data, headers=env["agent"]).status_code == 200
    env["clock"].now += timedelta(minutes=minutes)
    assert TestClient(app).post(HEARTBEAT, json=data, headers=env["agent"]).status_code == 200


def _stopped(env):
    """A calibrated session stopped by «Прервать»: `aborting`, its abort queued and never taken."""
    view = calibrate(env)
    view = post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    assert view["session"]["state"] == "aborting" and view["session"]["command"]["state"] == "queued"
    return view


def _agent_status(env, session_id):
    response = TestClient(app).get(f"/api/stock/vna/sessions/{session_id}",
                                   headers={**env["agent"], "X-Agent-Machine-Id": "pc-1"})
    assert response.status_code == 200, response.text
    return response.json()


def _restored_locally(env, session_id, serial=SERIAL, sta="a" * 64, ckit="b" * 64):
    return TestClient(app).post(f"/api/stock/vna/sessions/{session_id}/restored-locally",
                                json=dict(serial=serial, sta_sha256=sta, ckit_sha256=ckit),
                                headers={**env["agent"], "X-Agent-Machine-Id": "pc-1"})


def _close_without_vna(env, view, expect=200):
    return post(env, session_path(view, "/close-without-vna"), {"version": view["session"]["version"]}, expect)


def test_a_stopped_session_waiting_for_a_gone_vna_is_closed_without_it_and_fences_the_instrument(env):
    view = _stopped(env)
    session_id = view["session"]["id"]
    _vna_gone(env)
    view = state(env)
    assert view["device"]["vna_online"] is False
    assert view["session"]["can_close_without_vna"] is True and view["session"]["close_without_vna_reason"] is None
    closed = _close_without_vna(env, view)
    assert closed["session"] is None
    fence = closed["restore_fence"]
    assert fence["session_id"] == session_id and fence["can_waive_restore"] is True and fence["closed_by"]
    assert fence["note"] == "ждёт восстановления настроек прошлого сеанса" and fence["pc"] == "ОТК-ВАЦ"
    with env["sessions"]() as db:
        row = db.get(VnaSessionRow, UUID(session_id))
        assert row.state == "aborted" and row.error == "Закрыто без ВАЦ: настройки ВАЦ не восстановлены"
        assert row.snapshot["unrestored"]["reason"] == "Закрыто без ВАЦ"
        assert {c.op: c.status for c in db.scalars(select(VnaCommandRow).where(VnaCommandRow.op == "abort"))} == {"abort": "cancelled"}
    assert _events(env, "production.vna_bench_closed_without_vna") == 1
    status = _agent_status(env, session_id)
    assert status["state"] == "aborted" and status["lease_held"] is False and status["closed_unrestored"] is True
    # The VNA is back, but a new session waits for the agent to restore the old one's settings.
    control_heartbeat(env["agent"], version="2.15.0")
    refused = post(env, "/sessions", expect=409)
    assert refused["detail"] == {"code": "vna_unrestored",
                                 "message": "ВАЦ ждёт восстановления настроек прошлого сеанса (закрыт без ВАЦ)"}
    assert _restored_locally(env, session_id).status_code == 200
    assert _agent_status(env, session_id)["closed_unrestored"] is False
    assert state(env)["restore_fence"] is None
    assert _events(env, "production.vna_bench_restored_locally") == 1
    assert post(env, "/sessions")["session"]["status"] == "open"


@pytest.mark.parametrize("case", ["not_admin", "not_aborting", "claimed", "vna_online", "under_10_min", "old_agent"])
def test_close_without_vna_refuses_each_unmet_condition(env, monkeypatch, case):
    view = calibrate(env) if case == "not_aborting" else _stopped(env)
    if case == "claimed":
        assert env["stub"].poll()["op"] == "abort"   # the agent took the stop: it is in its hands now
    if case not in ("vna_online", "claimed", "not_aborting"):
        _vna_gone(env, minutes=5 if case == "under_10_min" else 11, version="2.14.3" if case == "old_agent" else "2.15.0")
    view = state(env)
    expected = {"not_admin": (403, "forbidden"), "not_aborting": (409, "stale"), "claimed": (409, "device_busy"),
                "vna_online": (409, "vna_online"), "under_10_min": (409, "too_early"), "old_agent": (409, "agent_restore_old")}[case]
    if case == "not_admin":
        controller = Actor(id=uuid4(), name="Контролёр", department="ОТК")
        with env["sessions"]() as db:   # the controller's own session: he reaches the admin gate, not a 404
            db.get(VnaSessionRow, UUID(view["session"]["id"])).operator_id = controller.id
            db.commit()
        monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
            actor=controller, email="qc@example.test", roles=frozenset({"qc"}), permissions={"quality": "edit"}))
    else:
        assert view["session"]["can_close_without_vna"] is False
        if case != "not_aborting":
            assert view["session"]["close_without_vna_reason"]
    refused = _close_without_vna(env, view, expect=expected[0])
    assert refused["detail"]["code"] == expected[1], refused
    if case == "old_agent":
        assert "2.15.0" in refused["detail"]["message"] and "2.14.3" in refused["detail"]["message"]
    if case == "under_10_min":
        assert "после" in refused["detail"]["message"]
    assert _events(env, "production.vna_bench_closed_without_vna") == 0


def test_a_stop_or_close_queued_for_an_absent_vna_says_what_it_waits_for(env):
    """03.12 / 07.12.2026: the banner names the VNA the stop or the close waits for, from the agent's own report."""
    view = _stopped(env)
    assert view["session"]["vna_wait"] is None   # the VNA is on line: the stop goes out on the agent's next poll
    _vna_gone(env, minutes=1)
    assert state(env)["session"]["vna_wait"] == f"Прерывание ждёт ВАЦ {SERIAL}: прибор не подключён"
    # The agent stops reporting altogether: the banner says so instead of blaming the VNA.
    env["clock"].now += timedelta(minutes=10)
    assert state(env)["session"]["vna_wait"] == f"Прерывание ждёт ВАЦ {SERIAL}: агент на ПК ОТК-ВАЦ не на связи"
    control_heartbeat(env["agent"], version="2.15.0")
    assert env["stub"].poll()["op"] == "abort"
    assert state(env)["session"]["vna_wait"] is None   # the agent took it: no longer waiting for the VNA


def test_a_close_queued_while_the_vna_is_off_waits_for_it_on_the_banner(env):
    view = calibrate(env)
    view = post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    assert view["session"]["state"] == "releasing" and view["session"]["vna_wait"] is None
    _vna_gone(env, minutes=1)
    assert state(env)["session"]["vna_wait"] == f"Закрытие сеанса ждёт ВАЦ {SERIAL}: прибор не подключён"


def test_a_claim_without_an_observed_serial_says_the_agent_does_not_see_the_vna(env):
    """07.12.2026: a close waited all weekend; the claim without a serial now names the cause, not a serial mismatch."""
    view = calibrate(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    response = TestClient(app).post(CLAIM, json=dict(machine_id="pc-1", kinds=["vna_control"]), headers=env["agent"])
    assert response.status_code == 409, response.text
    assert "Агент не видит ВАЦ" in response.text and "прочитайте серийный номер" not in response.text
    response = TestClient(app).post(CLAIM, json=dict(machine_id="pc-1", kinds=["vna_control"], observed_vna_serial="99999999"),
                                    headers=env["agent"])
    assert response.status_code == 409 and "прочитайте серийный номер" in response.text
    assert env["stub"].poll()["op"] == "release"   # with the session's serial the close goes out


def test_a_vna_never_seen_on_the_pc_counts_from_the_queued_stop(env):
    view = _stopped(env)
    with env["sessions"]() as db:
        db.query(DeviceRow).delete()
        db.commit()
    env["clock"].now += timedelta(minutes=5)
    control_heartbeat(env["agent"], version="2.15.0")
    with env["sessions"]() as db:
        db.query(DeviceRow).delete()
        db.commit()
    assert state(env)["session"]["close_without_vna_reason"].startswith("ВАЦ пропал меньше 10 минут назад")
    env["clock"].now += timedelta(minutes=6)
    control_heartbeat(env["agent"], version="2.15.0")
    with env["sessions"]() as db:
        db.query(DeviceRow).delete()
        db.commit()
    assert state(env)["session"]["can_close_without_vna"] is True
    assert _close_without_vna(env, view := state(env))["restore_fence"]["session_id"] == view["session"]["id"]


def test_restored_locally_checks_the_session_serial_and_is_idempotent(env):
    view = calibrate(env)
    session_id = view["session"]["id"]
    assert _restored_locally(env, session_id).status_code == 409   # an open session was never closed without its VNA
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    _vna_gone(env)
    _close_without_vna(env, state(env))
    assert _restored_locally(env, session_id, serial="other").status_code == 409
    assert _restored_locally(env, session_id, sta="A" * 64).status_code == 422   # the agent sends lower-case hex
    assert _restored_locally(env, session_id).status_code == 200
    assert _restored_locally(env, session_id).status_code == 200   # a lost answer: the same report again
    assert _restored_locally(env, session_id, ckit="c" * 64).status_code == 409
    assert _events(env, "production.vna_bench_restored_locally") == 1
    with env["sessions"]() as db:
        restored = db.get(VnaSessionRow, UUID(session_id)).snapshot["restored"]
        assert restored == dict(serial=SERIAL, sta_sha256="a" * 64, ckit_sha256="b" * 64)
    other_pc = TestClient(app).post(f"/api/stock/vna/sessions/{session_id}/restored-locally",
                                    json=dict(serial=SERIAL, sta_sha256="a" * 64, ckit_sha256="b" * 64),
                                    headers={**env["agent"], "X-Agent-Machine-Id": "pc-2"})
    assert other_pc.status_code in (403, 404, 409), other_pc.text


def test_only_an_admin_waives_a_lost_backup_and_the_waiver_lifts_the_fence(env, monkeypatch):
    _stopped(env)
    _vna_gone(env)
    fence = _close_without_vna(env, state(env))["restore_fence"]
    body = {"version": fence["version"]}
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
            actor=Actor(id=uuid4(), name="Контролёр", department="ОТК"), email="qc@example.test",
            roles=frozenset({"qc"}), permissions={"quality": "edit"}))
        assert env["admin"].get(URL + "/state").json()["restore_fence"]["can_waive_restore"] is False
        refused = post(env, f"/sessions/{fence['session_id']}/waive-restore", body, expect=403)
        assert refused["detail"]["code"] == "forbidden"
    assert post(env, f"/sessions/{fence['session_id']}/waive-restore", {"version": fence["version"] + 5}, expect=409)
    waived = post(env, f"/sessions/{fence['session_id']}/waive-restore", body)
    assert waived["restore_fence"] is None
    assert post(env, f"/sessions/{fence['session_id']}/waive-restore", body, expect=409)["detail"]["code"] == "stale"
    assert _events(env, "production.vna_bench_restore_waived") == 1
    assert _agent_status(env, fence["session_id"])["closed_unrestored"] is False
    control_heartbeat(env["agent"], version="2.15.0")
    assert post(env, "/sessions")["session"]["status"] == "open"


def test_the_fence_holds_for_every_way_a_session_opens(env):
    """One helper in `create`: the bench, Arinst and the ОТК measurement session all go through it."""
    _stopped(env)
    _vna_gone(env)
    _close_without_vna(env, state(env))
    with env["sessions"]() as db:
        repository = VnaSessionRepository(db)
        with pytest.raises(Exception, match="ВАЦ ждёт восстановления настроек прошлого сеанса"):
            repository.create(now=env["clock"].now, operator_id=db.scalar(select(VnaSessionRow.operator_id)),
                              machine_id="pc-1", purpose="bench", instrument_id=UUID(S2_INSTRUMENT),
                              instrument_serial=SERIAL, task_id=None, operation_id=None, product_position=None,
                              snapshot={}, steps=[])
        with pytest.raises(Exception, match="ВАЦ ждёт восстановления"):   # the same serial on another card
            repository.refuse_unrestored(uuid4(), SERIAL)
        repository.refuse_unrestored(uuid4(), "other")


def test_the_fence_finds_an_unrestored_session_behind_a_later_abort(env):
    """A later aborted session of the same VNA must not hide an earlier one still waiting for its restore."""
    _stopped(env)
    _vna_gone(env)
    fence = _close_without_vna(env, state(env))["restore_fence"]
    with env["sessions"]() as db:
        old = db.get(VnaSessionRow, UUID(fence["session_id"]))
        later = env["clock"].now + timedelta(minutes=5)
        db.add(VnaSessionRow(id=uuid4(), state="aborted", version=3, step=0, created_at=later, updated_at=later,
                             operator_id=old.operator_id, machine_id=old.machine_id, purpose=old.purpose,
                             instrument_id=old.instrument_id, instrument_serial=old.instrument_serial, task_id=None,
                             operation_id=None, product_position=None, snapshot={}, steps=[]))
        db.commit()
        repository = VnaSessionRepository(db)
        assert repository.unrestored(UUID(S2_INSTRUMENT), SERIAL).id == old.id
        with pytest.raises(Exception, match="ВАЦ ждёт восстановления"):
            repository.refuse_unrestored(UUID(S2_INSTRUMENT), SERIAL)
    assert state(env)["restore_fence"]["session_id"] == fence["session_id"]
    control_heartbeat(env["agent"], version="2.15.0")
    assert post(env, "/sessions", expect=409)["detail"]["code"] == "vna_unrestored"


def test_a_lost_device_answer_is_recovered_from_the_card(env):
    """24.11: a session stuck in recovery_required had no command, so the card offered no way out."""
    view = calibrate(env)
    with env["sessions"]() as session:
        row = session.get(VnaSessionRow, UUID(view["session"]["id"]))
        row.state, row.error = "recovery_required", "Ответ ВАЦ потерян; требуется остановка и восстановление"
        session.commit()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["command"] is None
    # Any other action — and a new session — names the way out instead of a generic «занят».
    refused = post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]}, expect=409)
    assert refused["detail"]["code"] == "recovery_required" and "«Прервать сеанс" in refused["detail"]["message"]
    refused = post(env, "/sessions", expect=409)
    assert refused["detail"]["code"] == "recovery_required"
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"], "drop_calibration": True})
    env["stub"].drive()
    assert state(env)["session"] is None
    assert post(env, "/sessions")["session"]["status"] == "open"


def test_assembly_session_records_each_connection_through_the_vswr_rule(env, monkeypatch):
    from copy import deepcopy

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-1", source_idempotency_key="vna", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ1", name="Кабель", quantity=2,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    view = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    assert view["session"]["status"] == "open"
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    # A СИ cannot be measured on the КБ grid: the plan says so instead of measuring.
    refused = post(env, session_path(view, "/plan"), {"target": dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))})
    assert refused["refusal"]["code"] == "other_calibration"
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["band_mhz"] == [1.0, 6000.0] and plan["norm_vswr"] == 1.5
    # 1,52: above the 1,5 norm, within norm + U (0,015 · 1,5² = 0,0338) — годно by this one measurement (owner
    # 04.12.2026: «убрать понятие на границе»), no re-measure, no controller (СТО п. 13.3, record_vswr).
    env["stub"].dut_vswr = 1.52
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"] and item["recorded_to"] == "изделие № 1"
    assert item["connections_total"] == 1 and [c["status"] for c in item["connections"]] == ["passed"]
    assert not item["verdict"]["decision_needed"] and item["verdict"]["uncertainty"] == pytest.approx(0.0338)
    view = state(env)
    refused = post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]},
                   expect=409)["detail"]
    assert refused["code"] == "stale"
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "assembly")).all()
        assert [r.connection_no for r in rows] == [1] and rows[0].vswr_measurement_id
        assert rows[0].result["repeat_of"] is None and "границ" not in rows[0].result["reason"]
    assert matings(env, env["ids"]["cable1"]) == 1 + 1   # the ACM calibration (no LOAD since 26.11) + one sweep
    # «Измерить заново»: a new item of the same position decides by itself again — only with the controller's reason
    # (0258, СТО ФРАК-002 п. 12.4.1): without it the bench refuses before the sweep, nothing is queued.
    env["stub"].dut_vswr = 1.6   # above norm + U — брак
    before = state(env)
    refused = measure(env, before, target, reason=" ", expect=409)["detail"]
    assert refused["code"] == "remeasure_reason"
    assert len(state(env)["session"]["items"]) == len(before["session"]["items"]) and env["stub"].poll() is None
    measure(env, state(env), target, reason="загрязнение соединителей")
    assert _events(env, "production.vna_bench_remeasure") == 0   # written when the result is stored, not on the press
    env["stub"].drive()
    new = state(env)["session"]["items"][-1]
    assert new["verdict"]["code"] == "fail" and new["verdict"]["final"] and new["connections_total"] == 1
    assert new["remeasure_reason"] == "загрязнение соединителей" and _events(env, "production.vna_bench_remeasure") == 1
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow
    with env["sessions"]() as session:
        stored = session.scalars(select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.attempt)).all()
        assert [(m.attempt, m.remeasure_reason) for m in stored] == [(1, None), (2, "загрязнение соединителей")]
    history = env["admin"].get(URL + "/history").json()["rows"]
    assert history[0]["attempt"] == 2 and history[0]["remeasure_reason"] == "загрязнение соединителей"
    assert history[1]["attempt"] == 1 and history[1]["remeasure_reason"] is None
    # Ревью #1273: the record refuses (a parallel session measured the item meanwhile) — a clean refusal, and no
    # re-measure journal event: it is written only with a stored result.
    from app.modules.production.domain import ProductionValidationError

    def refuse(*_args, **_kwargs):
        raise ProductionValidationError("Замер изделия изменился — обновите экран и решите по последнему замеру")
    monkeypatch.setattr(bench_api, "record_vswr", refuse)
    measure(env, state(env), target, reason="момент затяжки не соответствует")
    env["stub"].drive()
    assert _events(env, "production.vna_bench_remeasure") == 1
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "assembly")).all()
        assert all(r.result["repeat_of"] is None for r in rows)


def _legacy_border_assembly(env):
    """The latest КБ bench row and its «Замер КСВН» stored «на границе» before 04.12.2026 (the old rule)."""
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    with env["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "assembly").order_by(
            VnaBenchItemRow.created_at.desc(), VnaBenchItemRow.connection_no.desc())).first()
        row.verdict = "border"
        measurement = session.get(ProductionVswrMeasurementRow, row.vswr_measurement_id)
        with evidence_unlocked(session, "production_vswr_measurements"):
            measurement.verdict, measurement.verdict_reason, measurement.repeat_set = "border", "На границе допуска", None
        session.commit()


def assembly_session(env, monkeypatch):
    """A КБ session «VNA-1» (2 изделия, норма 1,5 в 1–6000 МГц), calibrated."""
    from copy import deepcopy

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-1", source_idempotency_key="vna", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ1", name="Кабель", quantity=2,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    return dict(kind="assembly", task_id=str(task_id), position=1)


@pytest.mark.parametrize(("decision", "code"), [("accept", "pass"), ("reject", "fail")])
def test_a_legacy_border_after_the_re_measure_is_decided_by_the_controller(env, monkeypatch, decision, code):
    """Серия до 04.12.2026: «на границе» → «Перемерить»; перемер тоже на границе → контролёр: «Принять» или «Брак».
    Новых таких серий нет (решает один замер), но открытые старые решаются как прежде."""
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    target = assembly_session(env, monkeypatch)
    env["stub"].dut_vswr = 1.5   # exactly the norm: stored «на границе» by the old rule
    view = state(env)
    measure(env, view, target)
    env["stub"].drive()
    _legacy_border_assembly(env)
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "border" and not item["verdict"]["decision_needed"]
    assert item["connections_total"] == 2 and item["connections"][1]["status"] == "pending"
    # No decision before the re-measure.
    refused = env["admin"].post(URL + session_path(state(env), f"/items/{item['id']}/decision"),
                                json={"version": state(env)["session"]["version"], "decision": decision},
                                headers=_csrf(env["admin"]))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_final"
    connect_next(env, item)
    _legacy_border_assembly(env)   # the old re-measure was again «на границе»
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "border" and item["verdict"]["decision_needed"] and not item["verdict"]["final"]
    # Ждёт решения контролёра: следующего подключения нет, «нужно ещё 2» не показывается.
    assert len(item["connections"]) == 2 and item["connections_total"] == 2 and item["verdict"]["reason"] is None
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/decision"), {"version": view["session"]["version"], "decision": decision})
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == code and item["verdict"]["final"] and not item["verdict"]["decision_needed"]
    assert item["verdict"]["reason"].startswith("Решение контролёра: " + ("принято" if decision == "accept" else "брак"))
    assert len(item["connections"]) == 2
    with env["sessions"]() as session:
        rows = session.scalars(select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.attempt)).all()
        assert [(r.verdict, r.verdict_manual) for r in rows] == [("border", False), ("border", False), (code, True)]
        assert rows[2].repeat_of == rows[0].id and rows[2].repeat_set and rows[2].max_vswr == rows[1].max_vswr
    passport = env["admin"].get(f"/api/production/vswr/tasks/{target['task_id']}/serials/1/passport")
    assert passport.status_code == 200, passport.text
    assert passport.json()["verdict"] == code
    view = state(env)
    again = env["admin"].post(URL + session_path(view, f"/items/{item['id']}/decision"),
                              json={"version": view["session"]["version"], "decision": decision}, headers=_csrf(env["admin"]))
    assert again.status_code == 409


ADHOC_ROWS = (   # «Тип/Серия» — вилки: стыкуются с розеткой 3,5 мм кабелей тестового стенда без перехода
    {"coaxArticle": "SMA-C174P", "coaxWire": "RG-174", "Наименование": "Вилка SMA на RG-174", "КСВ": "1,35", "Частота до, ГГц": "6",
     "Тип/Серия": "SMA-male"},
    {"coaxArticle": "SMA-C316F", "coaxWire": "RG-316", "Наименование": "Розетка SMA на RG-316", "КСВ": "≤1,35", "Частота до, ГГц": "6",
     "Тип/Серия": "SMA-male"},
    {"coaxArticle": "SMA-C316F", "coaxWire": "RG-174", "Наименование": "", "КСВ": "", "Частота до, ГГц": ""},
)


def test_adhoc_choices_and_norm_follow_the_generator_rule(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    response = env["admin"].get(URL + "/adhoc/choices")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cables"] == ["RG-174", "RG-316"]
    assert [c["article"] for c in body["connectors"]] == ["SMA-C174P", "SMA-C316F"]
    # Owner 02.12.2026: series → article with columns — the series and the kind read from «Тип/Серия», the maker, and the
    # cable types the connector is made for (no cable cards here: the wire names are their own types).
    assert body["connectors"][1] == {"article": "SMA-C316F", "name": "Розетка SMA на RG-316", "series": "SMA",
                                     "gender": "вилка", "angle": "прямой", "mount": "на кабель", "maker": "",
                                     "wires": ["RG-174", "RG-316"], "cable_types": ["RG-174", "RG-316"], "generic": False,
                                     "vswr_text": "≤1,35", "vswr": 1.35, "max_ghz": 6.0}
    assert body["cable_types"] == [{"type": "RG-174", "generic": None, "cards": []}, {"type": "RG-316", "generic": None, "cards": []}]
    norm = post(env, "/adhoc/norm", {"connector_a": "SMA-C174P", "connector_b": "SMA-C316F", "cable": "RG-316",
                                     "length_mm": 150})
    assert norm["status"] == "ok" and norm["vswrMax"] == 1.85 and norm["bandMhz"] == [1.0, 6000.0]
    unknown = post(env, "/adhoc/norm", {"connector_a": "SMA-X", "connector_b": "SMA-C316F", "cable": "RG-316",
                                        "length_mm": 150})
    assert unknown["status"] == "undefined" and "SMA-X" in unknown["reason"]
    post(env, "/adhoc/norm", {"connector_a": "SMA-C174P", "connector_b": "SMA-C316F", "cable": "RG-316",
                              "length_mm": 0}, expect=422)


@pytest.mark.parametrize("dut_vswr,code", [(1.85, "pass"), (1.9, "pass"), (2.0, "fail")])
def test_adhoc_assembly_is_decided_by_one_measurement(env, monkeypatch, dut_vswr, code):
    """Сборка из базы (владелец 04.12.2026): решает один замер — ≤ норма 1,85 + U (0,015 · 1,85² = 0,0513) — годна,
    выше — не годна; ни перемера, ни решения контролёра; паспорт — сразу."""
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    second_cable(env, False)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    env["stub"].dut_vswr = dut_vswr
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == code and item["verdict"]["final"] and item["connections_total"] == 1
    assert not item["verdict"]["decision_needed"] and [c["no"] for c in item["connections"]] == [1]
    assert "границ" not in (item["verdict"]["reason"] or "")
    view = state(env)
    assert post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]},
                409)["detail"]["code"] == "stale"
    refused = env["admin"].post(URL + session_path(view, f"/items/{item['id']}/decision"),
                                json={"version": view["session"]["version"], "decision": "accept"}, headers=_csrf(env["admin"]))
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_final"
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    if code == "fail":   # владелец 17.12.2026: паспорта нет без годного замера
        assert response.status_code == 409 and response.json()["detail"]["code"] == "not_passed"
        return
    assert response.status_code == 200, response.text
    assert response.json()["verdict"] == code


def test_adhoc_judges_every_point_with_the_u_of_its_own_band():
    """Review #1191: as a КБ of a task (`vswr.point_uncertainty`) — norm 1,30: 1,328 at 8 ГГц is above 1,30 + U 0,0254
    (formula (1)) while the peak 1,330 at 12 ГГц is within its own U 0,0338 (formula (2)): брак, not a pass by the peak."""
    from app.modules.production.instrument_norms import uncertainty_for
    from app.workflows.vna_bench_api import _adhoc_uncertainty

    def g(value):
        return complex((value - 1) / (value + 1))

    def sweep(at_eight):
        reflection = (g(1.10), g(at_eight), g(1.33))
        return TwoPort((1e9, 8e9, 12e9), reflection, (0.9 + 0j,) * 3, (0.9 + 0j,) * 3, reflection)

    table = uncertainty_for("S50180")
    assert _adhoc_uncertainty(table, sweep(1.328), 1.30, 12000.0) == (0.0254, True)
    assert _adhoc_uncertainty(table, sweep(1.32), 1.30, 12000.0) == (0.0338, False)   # the peak's own U: годна
    assert _adhoc_uncertainty(None, sweep(1.328), 1.30, 12000.0) == (None, False)


def _legacy_border_adhoc(env):
    with env["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc").order_by(
            VnaBenchItemRow.created_at.desc(), VnaBenchItemRow.connection_no.desc())).first()
        row.verdict = "border"
        session.commit()


def test_a_legacy_adhoc_border_is_re_measured_decided_and_gets_a_passport(env, monkeypatch):
    """«Собрать сборку из базы» (владелец 01.12.2026): серия до 04.12.2026 — перемер «на границе», решение контролёра и
    «Паспорт качества № <дата>-<id>» без заводского номера и номера заказа."""
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    second_cable(env, False)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["norm_vswr"] == 1.85 and plan["band_mhz"] == [1.0, 6000.0]   # «ОТК — переход» from 1 МГц (изм. 1)
    assert plan["connection_hint"].startswith("Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм: сторона А (SMA-C174P)")
    env["stub"].dut_vswr = 1.85   # exactly the norm: stored «на границе» by the old rule
    measure(env, state(env), target)
    env["stub"].drive()
    _legacy_border_adhoc(env)
    item = state(env)["session"]["items"][-1]
    assert item["target"]["kind"] == "adhoc" and item["target"]["name"] == "Сборка SMA-C174P – SMA-C316F, RG-316, 150 мм"
    assert item["verdict"]["code"] == "border" and not item["verdict"]["final"] and item["connections_total"] == 2
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    assert response.status_code == 409 and response.json()["detail"]["code"] == "not_final"
    connect_next(env, item)
    _legacy_border_adhoc(env)   # the old re-measure was again «на границе»
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "border" and item["verdict"]["decision_needed"] and len(item["connections"]) == 2
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/decision"), {"version": view["session"]["version"], "decision": "reject"})
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "fail" and item["verdict"]["final"] and item["verdict"]["reason"].startswith("Решение контролёра: брак")
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc")).all()
        assert len(rows) == 2 and all(r.adhoc["cable"] == "RG-316" and r.adhoc["norm"]["vswrMax"] == 1.85 for r in rows)
        assert all(r.task_id is None and r.instrument_id is None and r.vswr_measurement_id is None for r in rows)
        peaks = [r.result["worst_vswr"] for r in rows]
    assert matings(env, env["ids"]["cable1"]) == 1 + 2   # the ACM calibration + two sweeps
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    # Брак контролёра: паспорта нет (владелец 17.12.2026 — только годной сборке).
    assert response.status_code == 409 and response.json()["detail"]["code"] == "not_passed"
    with env["sessions"]() as session:   # the same series decided «годно» — the passport with both connections
        last = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc").order_by(
            VnaBenchItemRow.created_at.desc(), VnaBenchItemRow.connection_no.desc())).first()
        last.result = {**last.result, "decision": {**last.result["decision"], "verdict": "pass"}}
        session.commit()
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    assert response.status_code == 200, response.text
    passport = response.json()
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4}-[0-9A-F]{6}", passport["adhoc"]["number"])
    assert passport["product"]["factory_number"] is None and passport["certificate"]["order_number"] == ""
    assert passport["verdict"] == "pass" and passport["checks"][0]["measurement"]["verdict_manual"]
    assert [row["value"] for row in passport["certificate"]["parameters"]] == ["SMA-C174P", "SMA-C316F", "0,15", "RG-316"]
    # Two connections (first and the re-measure) — their spread goes into the passport (СТО-002 изм. 1 к ред. 3, 12.4.3).
    assert passport["checks"][0]["measurement"]["vswr_spread"] == pytest.approx(max(peaks) - min(peaks))


def test_adhoc_without_a_defined_norm_is_measured_and_the_controller_decides(env, monkeypatch):
    """Норма КСВН сборки не определена (владелец 03.12.2026): замер не отклоняется — ВАЦ пишет развёртку и пик, вердикт
    «норма не определена — решает контролёр», «Принять» / «Брак» — как у «на границе»."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "КСВ": ""}, ADHOC_ROWS[1])
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    second_cable(env, False)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["norm_vswr"] is None and "не определена" in plan["no_norm_reason"]
    env["stub"].dut_vswr = 1.6
    measure(env, state(env), target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "not_assessed" and not item["verdict"]["final"]
    assert item["verdict"]["decision_needed"] and item["verdict"]["worst_vswr"] is not None and item["trace"]
    assert item["verdict"]["reason"] == "Норма КСВН не определена — решает контролёр"
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    assert response.status_code == 409
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/decision"), {"version": view["session"]["version"], "decision": "accept"})
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"]
    assert "норма КСВН не определена" in item["verdict"]["reason"]
    response = env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))
    assert response.status_code == 200, response.text
    assert response.json()["verdict"] == "pass"
    assert response.json()["checks"][0]["measurement"]["vswr_spread"] is None   # one connection — no spread
    assert response.json()["norm"]["status"] == "undefined" and response.json()["norm"]["vswr_max"] is None


def _no_norm_measured(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "КСВ": ""}, ADHOC_ROWS[1])
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    second_cable(env, False)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    env["stub"].dut_vswr = 1.6
    measure(env, view, target)
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def test_adhoc_without_norm_reject_is_final_and_a_second_decision_is_refused(env, monkeypatch):
    item = _no_norm_measured(env, monkeypatch)
    view = state(env)
    decision = session_path(view, f"/items/{item['id']}/decision")
    post(env, decision, {"version": view["session"]["version"], "decision": "reject"})
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "fail" and item["verdict"]["final"] and not item["verdict"]["decision_needed"]
    assert item["verdict"]["reason"].startswith("Решение контролёра: брак — норма КСВН не определена")
    view = state(env)
    response = post(env, decision, {"version": view["session"]["version"], "decision": "accept"}, expect=409)
    assert response["detail"]["code"] == "stale"
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "fail"


def test_adhoc_not_judged_without_the_no_norm_mark_stays_final(env, monkeypatch):
    item = _no_norm_measured(env, monkeypatch)
    with env["sessions"]() as session:
        row = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc")).one()
        row.result = {key: value for key, value in row.result.items() if key != "no_norm"}
        session.commit()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "not_assessed" and item["verdict"]["final"]
    assert not item["verdict"]["decision_needed"]


def test_adhoc_unknown_connector_has_no_norm_but_is_still_planned_or_refused_for_its_adapter(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-X", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None or plan["refusal"]["code"] != "no_norm"
    if plan["refusal"] is None:
        assert plan["norm_vswr"] is None and "не определена" in plan["no_norm_reason"] and "SMA-X" in plan["no_norm_reason"]


def test_adhoc_assembly_goes_through_a_characterized_adapter_or_asks_to_measure_it_first(env, monkeypatch):
    """Владелец 01.12.2026: у стенда кабели с концами SMA, остальное — через переходы реестра; поправку ERP учитывает
    сама по файлу перехода, без файла — «Сначала померьте переход СИ.0xx»."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    adapter = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter, version=1, inventory_number="СИ.031", name="Переходник SMA male–SMA male",
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", serial_number=""))
        session.flush()
        RfRepository(session).save(adapter, RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35"))
        session.commit()
    second_cable(env, False)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    refused = post(env, session_path(view, "/plan"), {"target": target})
    assert refused["refusal"]["code"] == "adapter_uncharacterized"
    assert refused["refusal"]["message"].startswith("Сначала померьте переход СИ.031 (3,5 мм вилка – 3,5 мм вилка)")
    assert refused["adapter_to_measure"]["number"] == "СИ.031" and refused["adapters"][0]["characterized"] is False
    measure(env, state(env), target, expect=409)
    # The adapter's own file on the «ОТК — переход» grid: an ideal thru — the item reads the same after the correction.
    def upload(day, stop_hz=18e9, bad_from_hz=None, flat_vswr=None):
        points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
        points = [f for f in points if f <= stop_hz]
        s11 = [gamma(flat_vswr) if flat_vswr else gamma(1.12) if bad_from_hz is not None and f > bad_from_hz else 0j
               for f in points]  # 1,12 vs norm 1,06
        content = touchstone(points, s11, [1 + 0j] * len(points))
        file_id = uuid4()
        with env["sessions"]() as session:
            session.add(ProductionInstrumentFileRow(id=file_id, instrument_id=adapter, kind="Прочее",
                        file_name=f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, СИ.031.s2p", content=content,
                        uploaded_at=env["clock"].now + timedelta(minutes=len(uploads)),
                        uploaded_by=session.scalar(select(VnaSessionRow.operator_id))))
            session.commit()
        uploads.append(day)
        return file_id
    uploads = []

    def refusal():
        return post(env, session_path(view, "/plan"), {"target": target})["refusal"]["message"]
    today = env["clock"].now.date()
    upload(today - timedelta(days=400))                   # СТО 15.3: older than the 12-month control
    assert "старше 12 мес." in refusal() and "Сначала померьте переход СИ.031" in refusal()
    upload(today - timedelta(days=2), stop_hz=3e9)        # СТО 12.5.3: the item's band is above the applicability
    assert "пригоден до 2,99 ГГц, а полоса изделия — до 6 ГГц" in refusal()
    short = upload(today - timedelta(days=2), bad_from_hz=3e9)   # full band, a clear excess over the norm above 3 GHz
    assert "пригоден до 3 ГГц, а полоса изделия — до 6 ГГц" in refusal()
    # The owner's «допущен до 6 ГГц» on that file extends the usable band (СИ.034 «до 12 ГГц» reads the same way).
    with env["sessions"]() as session:
        session.add(InstrumentConcessionRow(id=uuid4(), instrument_id=adapter, file_id=short, fmax_ghz=6, worst_vswr=1.2,
                    worst_vswr_ghz=3, max_loss_db=0.1, max_loss_ghz=3, granted_at=env["clock"].now,
                    granted_by=uuid4(), granted_by_name="Владелец"))
        session.commit()
    assert post(env, session_path(view, "/plan"), {"target": target})["refusal"] is None
    with env["sessions"]() as session:
        session.query(InstrumentConcessionRow).update({"withdrawn_at": env["clock"].now, "withdrawn_by": uuid4(),
                                                       "withdrawn_by_name": "Владелец"})
        session.commit()
    assert "пригоден до 3 ГГц" in refusal()                 # without (or after withdrawal) the band is cut again
    upload(today - timedelta(days=1), flat_vswr=1.07)   # «на границе»: 1,07 vs 1,06 ± U(1,07) = 0,017
    assert post(env, session_path(view, "/plan"), {"target": target})["refusal"] is None  # ±U alone never cuts the band
    upload(today - timedelta(days=1))
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["adapters"] == [dict(end="A", instrument_id=str(adapter), number="СИ.031",
        name="Переходник SMA male–SMA male", article="", serial_number="", grn="",
        text="3,5 мм вилка – 3,5 мм вилка", characterized=True, corrected=True, reversed=False, side_to_port=1,
        turnable=True)]
    env["stub"].dut_vswr = 1.2
    measure(env, state(env), target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and abs(item["verdict"]["worst_vswr"] - 1.2) < 0.01
    assert item["plan"]["adapters"][0]["characterized"]
    assert matings(env, adapter) == 2                    # the adapter mated the cable and the item on that sweep
    # Owner 02.12.2026: S2VNA removes the adapter on its screen too, and its result is checked against ERP's.
    assert env["stub"].downloads and item["verdict"]["instrument_check"]["status"] == "ok"
    assert item["verdict"]["instrument_check"]["line"].startswith("Сверка с поправкой ВАЦ: расхождение КСВН ≤ 0,000")
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        screens = [s for s in row.steps if s["op"] == "apply_screen" and s["args"].get("deembed")]
        assert screens[-1]["args"]["deembed"]["ports"][0]["port"] == 1   # side А of the item, adapter on port 1
        foreign = TestClient(app).get(f"/api/stock/vna/sessions/{row.id}/deembed/"
                                      f"{screens[-1]['args']['deembed']['ports'][0]['sha256']}",
                                      headers={**env["agent"], "X-Agent-Machine-Id": "pc-2"})
        assert foreign.status_code in (403, 409)
    from app.modules.production import adapter_files   # the file check shared with the КБ plan
    monkeypatch.setattr(adapter_files, "RECHECK_MATINGS", 1)   # СТО 15.3: the next control after N matings (per end)
    assert "1 сочленений, контроль — каждые 1" in refusal()
    monkeypatch.setattr(adapter_files, "RECHECK_MATINGS", 1000)
    env["stub"].s2vna_skew = 0.05                        # the instrument disagrees: ERP still judges, the line warns
    measure(env, state(env), target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass"
    assert item["verdict"]["instrument_check"]["status"] == "warn"
    assert "проверьте переход на порту 1" in item["verdict"]["instrument_check"]["line"]
    # Review #1112: S2VNA did not take the network — the item is measured and judged by ERP all the same.
    env["stub"].s2vna_skew, env["stub"].deembed_fails = 0.0, "S2VNA не принял файл поправки порта 1"
    measure(env, state(env), target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass"
    assert item["verdict"]["instrument_check"] == dict(
        status="error", line="Сверка с поправкой ВАЦ не выполнена: S2VNA не принял файл поправки порта 1")
    # An agent before 2.14.0 gets no networks at all: ERP-only correction as before, nothing to cross-check.
    env["stub"].deembed_fails = ""
    control_heartbeat(env["agent"], version="2.13.8")
    downloads = len(env["stub"].downloads)
    measure(env, state(env), target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["instrument_check"] is None
    assert len(env["stub"].downloads) == downloads


def test_a_re_measure_of_a_legacy_border_decides_by_itself_by_norm_plus_u():
    """Замер «на границе» до 04.12.2026: перемер решает сам по одному замеру — ≤ норма + U — годно, выше — брак;
    контролёр больше не нужен."""
    from decimal import Decimal
    from types import SimpleNamespace

    from app.modules.production.vswr import VswrVerdict, decide_by_rule

    norm, u = Decimal("1.30"), Decimal("0.03")
    first = SimpleNamespace(id=uuid4(), attempt=1, verdict=VswrVerdict.BORDER, repeat_of=None, repeat_set=(),
                            max_vswr=Decimal("1.32"), max_vswr_mhz=Decimal("5000"), uncertainty=u)
    verdict, reason, repeat_of, done = decide_by_rule(Decimal("1.20"), Decimal("4000"), norm, u, [first])
    assert verdict is VswrVerdict.PASS and repeat_of == first.id and done and reason.startswith("Перемер: ")
    verdict, _, _, done = decide_by_rule(Decimal("1.40"), Decimal("4000"), norm, u, [first])
    assert verdict is VswrVerdict.FAIL and done
    verdict, reason, repeat_of, done = decide_by_rule(Decimal("1.31"), Decimal("4000"), norm, u, [first])
    assert verdict is VswrVerdict.PASS and repeat_of == first.id and done and "границ" not in reason
    # Without a legacy origin: a plain measurement, no repeat link.
    assert decide_by_rule(Decimal("1.31"), Decimal("4000"), norm, u, [])[2:] == (None, ())


def test_a_kb_re_measure_of_a_legacy_border_is_good_without_a_decision(env, monkeypatch):
    target = assembly_session(env, monkeypatch)
    env["stub"].dut_vswr = 1.5
    measure(env, state(env), target)
    env["stub"].drive()
    _legacy_border_assembly(env)
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "border" and not item["verdict"]["final"]
    env["stub"].dut_vswr = 1.52   # the re-measure: above the norm, within norm + U
    item = connect_next(env, item)
    assert item["verdict"]["code"] == "pass" and item["verdict"]["final"] and not item["verdict"]["decision_needed"]
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "assembly")
                               .order_by(VnaBenchItemRow.created_at)).all()
        assert rows[1].result["repeat_of"] == str(rows[0].vswr_measurement_id)
    view = state(env)
    refused = env["admin"].post(URL + session_path(view, f"/items/{item['id']}/decision"),
                                json={"version": view["session"]["version"], "decision": "accept"}, headers=_csrf(env["admin"]))
    assert refused.status_code == 409


def test_adhoc_refuses_an_unreadable_connector_type_and_an_undescribed_cable_end(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "непонятно"}, ADHOC_ROWS[1])
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"]["code"] == "no_adapter" and "не читается «Тип/Серия»" in plan["refusal"]["message"]
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    with env["sessions"]() as session:   # the port 1 cable of the session has no RF interfaces in the registry
        row = session.get(VnaSessionRow, UUID(view["session"]["id"]))
        cables = [dict(c) for c in row.snapshot["cables"]]
        cables[0]["instrument_id"] = str(uuid4())
        row.snapshot = {**row.snapshot, "cables": cables}
        session.commit()
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"]["code"] == "no_adapter" and "не описан ВЧ-разъём" in plan["refusal"]["message"]


def connect_next(env, item):
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/connections"), {"version": view["session"]["version"]})
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def test_refused_sweep_holds_no_connection_and_the_same_connection_is_taken_again(env):
    view = calibrate(env)
    env["stub"].dut_vswr = 1.065
    measure(env, view)
    env["stub"].drive()
    _legacy_border_item(env)   # a legacy 3-connection series (before 04.12.2026)
    item = state(env)["session"]["items"][0]
    env["stub"].corrupt = 1
    item = connect_next(env, item)
    assert [c["status"] for c in item["connections"]] == ["passed", "pending", "pending"]   # 2 is not used up
    assert item["refusal"] and state(env)["calibration"]["valid"]
    item = connect_next(env, item)
    item = connect_next(env, item)
    assert item["verdict"]["final"] and [c["no"] for c in item["connections"]] == [1, 2, 3]
    with env["sessions"]() as session:
        refused = session.execute(select(func.count()).select_from(VnaBenchItemRow)).scalar()
        assert refused == 3   # three counted connections; the refused sweep is not a row
    assert matings(env, env["ids"]["dut"]) == 2 * 4                        # the refused sweep was a mating too
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    with env["sessions"]() as session:
        assert session.scalar(select(func.count()).select_from(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"])) == 3


def test_a_legacy_border_series_restarts_after_a_recalibration(env):
    view = calibrate(env)
    env["stub"].dut_vswr = 1.065
    measure(env, view)
    env["stub"].drive()
    _legacy_border_item(env)   # a legacy 3-connection series (before 04.12.2026)
    item = connect_next(env, state(env)["session"]["items"][0])
    assert len(item["connections"]) == 3 and item["connections"][1]["status"] == "passed", (item["connections"], item["refusal"])
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert_calibrated(env, state(env))
    item = connect_next(env, item)
    with env["sessions"]() as session:
        rows = session.scalars(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "instrument")
                               .order_by(VnaBenchItemRow.created_at)).all()
        assert [r.connection_no for r in rows] == [1, 2, 1] and len({r.group_id for r in rows}) == 2
        steps = session.scalar(select(VnaSessionRow.steps))
        assert any("серия повтора начата заново" in s.get("label", "") for s in steps)
        first, last = rows[0].result["calibration"], rows[-1].result["calibration"]
        assert first["check_id"] != last["check_id"]
    # The new series starts under the new calibration and its connection 1 decides by itself (СТО п. 13.3, 04.12.2026).
    assert [c["status"] for c in item["connections"]] == ["passed"] and item["verdict"]["final"]


def deepcopy(value):
    from copy import deepcopy as copy
    return copy(value)


def test_measuring_the_same_object_again_needs_the_controllers_reason(env):
    """0258, СТО ФРАК-002 п. 12.4.1: «Измерить заново» — только по решению контролёра и с причиной в ERP. Первый замер
    причины не требует; повторный без неё отказан до развёртки; причина видна в объекте сеанса и в журнале сеанса."""
    view = measure(env, calibrate(env), reason="")
    assert view["session"]["items"][-1]["remeasure_reason"] is None
    env["stub"].drive()
    refused = measure(env, state(env), reason="  ", expect=409)
    assert refused["detail"]["code"] == "remeasure_reason" and "12.4.1" in refused["detail"]["message"]
    again = measure(env, state(env), reason="  загрязнение   соединителей ")
    assert again["session"]["items"][-1]["remeasure_reason"] == "загрязнение соединителей"
    assert _events(env, "production.vna_bench_remeasure") == 0   # journaled once the result is stored
    # The СИ's record — its measurement file in the card — carries the reason in its comment header.
    env["stub"].drive()
    from app.modules.production.infrastructure import ProductionInstrumentFileRow
    with env["sessions"]() as db:
        files = [bytes(row.content) for row in db.scalars(select(ProductionInstrumentFileRow)
                                                           .order_by(ProductionInstrumentFileRow.uploaded_at))]
    assert files and "Remeasure reason=загрязнение соединителей" in files[-1].decode("utf-8")
    assert _events(env, "production.vna_bench_remeasure") == 1
    assert not any("Remeasure reason" in content.decode("utf-8", "replace") for content in files[:-1])


def test_a_reason_in_the_instrument_file_header_never_poses_as_its_fields():
    """Ревью #1273: шапку .s2p СИ читают по меткам (`calibration=`, «… at <ISO>», `ACM serial=`, `captured=`). Причина —
    свободный текст: в шапке она без «=» и без отдельного «at», и паспорт берёт настоящие поля, а не её."""
    from datetime import date

    from app.modules.production.instrument_characterization import Characterization, _calibrated
    from app.modules.production.instrument_passport_sheet import _acm_serial
    from app.workflows.vna_bench_api import header_reason

    sneaky = ("плохой контакт at 2020-01-01T00:00 ACM serial=X9 calibration=2019-01-01T00:00\n"
              "captured=2018-01-01T00:00")
    line = f"Remeasure reason={header_reason(sneaky)}"
    assert line.count("=") == 1 and "\n" not in line and " at " not in line and "captured=" not in line
    head = ("Operator=Контролёр; tool=ERP bench session x; calibration=; check=; load_check=not_required",
            "VNA serial=26030095; ACM serial=26140008")
    neutral = Characterization("a.s2p", date(2026, 12, 8), "Контролёр", (), (*head, line))
    assert _calibrated(neutral.comments) is None and _acm_serial(neutral) == "26140008"
    assert _calibrated((*head, f"Remeasure reason={sneaky}")) == datetime(2020, 1, 1)   # what the reason would have posed as without neutralising


# ---- «Стенд ВАЦ: переход 3,5 мм показан как 3,5 мм, а не как SMA» (владелец 21.12.2026) --------------------------------

def _adapter_card(name="Переход коаксиальный ADP1A-35F-35F (3,5 мм розетка – 3,5 мм розетка)", **fields):
    return ProductionInstrumentRow(id=uuid4(), version=1, inventory_number="ВО.901", name=name, instrument_type="Оснастка",
                                   kind="Принадлежность", status="Действует", **fields)


def test_face_text_shows_the_real_series_but_mates_as_before():
    from app.workflows.vna_bench_api import _face, _face_text, _mates

    f35 = _face(port("3.5mm", male=False))
    sma = _face(port("SMA", male=True))
    n_plug = _face(port("N", male=True))
    assert _face_text(f35) == "3,5 мм розетка" and _face_text(sma) == "SMA вилка" and _face_text(n_plug) == "N вилка"
    assert " – ".join(_face_text(f) for f in (f35, f35)) == "3,5 мм розетка – 3,5 мм розетка"      # F–F precision adapter
    assert " – ".join(_face_text(f) for f in (f35, sma)) == "3,5 мм розетка – SMA вилка"           # mixed
    assert " – ".join(_face_text(f) for f in (sma, n_plug)) == "SMA вилка – N вилка"                # N/SMA cable
    # The mating logic is untouched: 3,5 мм still keys as SMA, compares, sorts and serialises as the plain pair.
    assert f35 == ("SMA", "розетка") and _mates(f35, sma) and not _mates(f35, f35) and not _mates(sma, n_plug)
    assert sorted([n_plug, f35, sma]) == [("N", "вилка"), ("SMA", "вилка"), ("SMA", "розетка")]
    import json
    assert json.dumps(f35, ensure_ascii=False) == '["SMA", "розетка"]'


def test_identity_fields_are_separate_and_omitted_when_empty():
    from app.workflows.vna_bench_api import _adapter_model, _ident

    full = _adapter_card(article="ADP1A-35F-35F", serial_number="ZZ-0001", warehouse_grn="TST.26.000001")
    assert _ident(full) == dict(article="ADP1A-35F-35F", serial_number="ZZ-0001", grn="TST.26.000001")
    # No article: the model of the card name; none there either: empty, never a dash.
    assert _ident(_adapter_card(serial_number="", warehouse_grn=""))["article"] == "ADP1A-35F-35F"
    bare = _ident(_adapter_card(name="Переходник", article="", serial_number="", warehouse_grn=""))
    assert bare == dict(article="", serial_number="", grn="")
    # Each field absent in turn.
    for missing in ("article", "serial_number", "warehouse_grn"):
        fields = {**dict(article="S-312", serial_number="ZZ-0001", warehouse_grn="TST.26.000001"), missing: ""}
        ident = _ident(_adapter_card(name="Переходник", **fields))
        assert sorted(k for k, v in ident.items() if not v) == [{"warehouse_grn": "grn"}.get(missing, missing)]
    assert _adapter_model("Кабель C50SMNM.2 (SMA – N)") == "C50SMNM.2" and _adapter_model("Переход") == ""


def test_chain_choices_carry_the_real_series_and_identity(env):
    """The «заменить» list of the item's chain: same candidates, 3,5 мм words, article/зав. №/ГРН as own fields."""
    from app.workflows import vna_bench_api as bench_api

    with env["sessions"]() as session:
        extra = _adapter_card(article="ADP1A-35F-35F", serial_number="ZZ-0001", warehouse_grn="TST.26.000001")
        session.add(extra)
        session.flush()
        RfRepository(session).save(extra.id, RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт"))
        session.commit()
        details = RfRepository(session).list()
        option = bench_api._chain_option(session.get(ProductionInstrumentRow, extra.id), details[extra.id], True, False)
    assert option["text"] == "3,5 мм розетка – 3,5 мм розетка"
    assert (option["article"], option["serial_number"], option["grn"]) == ("ADP1A-35F-35F", "ZZ-0001", "TST.26.000001")
