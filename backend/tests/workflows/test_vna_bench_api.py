"""«ВАЦ — рабочее место» end to end: the S5 screen's API against a stub protocol-v2 agent (S3 + S4)."""

import base64
import hashlib
from pathlib import Path
import re
from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow,
                                                   SqlAlchemyProductionReadUnitOfWork, SqlAlchemyProductionUnitOfWork)
from app.modules.production.instrument_concession_infrastructure import InstrumentConcessionRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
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
from app.modules.warehouse.scan_agents import ScanAgentRow
from app.shared.http_auth import Principal, authenticated_principal
from app.shared.identity import Actor
from app.shared.persistence import AuditEventRow
from app.workflows.vna_bench_api import _agent_code
from tests.identity.test_api_tokens import _bearer, _csrf, _issue, _login, tokens_api  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import CLAIM, HEARTBEAT, NAME, S2_INSTRUMENT, capture  # noqa: F401

URL = "/api/production/vna-bench"
SERIAL, ACM_SERIAL = "26030095", "26140008"
OPS = ["device_status", "apply_screen", "acm_confidence", "store_memory", "release", "read_kit"]
TEMPS = {"vna_c": [30.0, 30.5], "acm_c": 29.8}
KIT = [dict(label="OPEN-F", type="OPEN"), dict(label="SHORT-F", type="SHORT"), dict(label="LOAD-F", type="LOAD"),
       dict(label="MA6666A", type="THRU")]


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

    def sweep(self, profile):
        if self.corrupt:
            self.corrupt -= 1
            return b"# HZ S RI R 50\n1 nan 0 0 0 0 0 0 0\n"
        f = grid(profile)
        n = len(f)
        if self.connected and self.connected[0] == "kit":
            standard = KitStandard(**{k: v for k, v in self.connected[1].items() if k in ("type", "label")})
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
        if op == "prepare":
            result.update(ready=True, backup_id=str(uuid4()), state_saved=True, kit_assignments_saved=True)
        elif op == "apply_profile":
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


def measure(env, view, target=None, expect=200):
    target = target or dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    return post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": target}, expect)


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


def test_target_list_imported_capture_uses_moscow_day(env):
    content = b"! captured=2026-10-31T22:30:00+00:00\n" + touchstone([1e7, 18e9], [0j, 0j], [1 + 0j, 1 + 0j])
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
    """Owner 04.12.2026: the label prints by itself after the record — once; «Повторить печать» queues it again."""
    label_agent(env)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["recorded_at"] is not None and item["label_status"] == "queued"
    assert item["label_message"] == "Этикетка напечатана"
    jobs = label_jobs(env)
    assert len(jobs) == 1
    with env["sessions"]() as session:
        stored = session.scalar(select(VnaBenchItemRow)).result["label"]
        assert stored["job_ids"] == [str(jobs[0])]
    view = state(env)
    post(env, session_path(view, f"/items/{item['id']}/record"), {"version": view["session"]["version"]})
    assert len(label_jobs(env)) == 1   # recording again prints nothing
    view = post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]})
    assert view["session"]["items"][0]["label_status"] == "queued" and len(label_jobs(env)) == 2


def test_printer_offline_keeps_the_record_and_retry_prints(env):
    label_agent(env, online=False)
    view = calibrate(env)
    measure(env, view)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["recorded_at"] is not None and item["label_status"] == "offline" and label_jobs(env) == []
    label_agent(env)
    view = state(env)
    view = post(env, session_path(view, f"/items/{item['id']}/label"), {"version": view["session"]["version"]})
    item = view["session"]["items"][0]
    assert item["label_status"] == "queued" and len(label_jobs(env)) == 1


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
    env["stub"].acm_serial, env["stub"].temps = ACM_SERIAL, dict(TEMPS)
    with env["sessions"]() as session:
        session.add(VnaCheckRow(id=uuid4(), instrument_id=UUID(S2_INSTRUMENT), kind="control_standard", passed=False,
                                performed_at=env["clock"].now, recorded_at=env["clock"].now, source="weekly-failed",
                                payload_hash="b" * 64, operator="", actor="", calibration_id="", acm_serial="", profile="",
                                standard_inventory="СИ.009", reference="", vswr_dev=0.05, vswr_limit=0.02,
                                s21_dev_db=0.01, s21_limit_db=0.1, note=""))
        session.commit()
    assert measure(env, view, expect=409)["detail"]["code"] == "control_failed"
    assert state(env)["due"][0] == {**state(env)["due"][0], "kind": "weekly", "status": "failed"}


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
    # Weekly: СИ.009 against its reference curve, measured on the same grid.
    stub.connected = None
    with env["sessions"]() as session:
        profile = session.scalar(select(VnaSessionRow)).snapshot["profile"]
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=env["ids"]["standard"], kind="Прочее",
                    file_name="Замер ВАЦ S50180, калибровка АКМ, 16.11.2026, зав. N8B140.s2p", content=stub.sweep(profile),
                    uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(VnaSessionRow.operator_id)),
                    is_reference=True))
        session.commit()
    view = state(env)
    view = post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "weekly"})
    stub.drive()
    check = state(env)["session"]["checks"][1]
    view = state(env)
    post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
    stub.drive()
    assert state(env)["session"]["checks"][1]["status"] == "passed"
    # Monthly: 6650F27 read from S2VNA, each standard three times.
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
        assert kinds == [("session", True), ("flex", True), ("control_standard", True), ("kit_standards", True)]
        assert session.scalar(select(func.count()).select_from(VnaBenchItemRow).where(
            VnaBenchItemRow.kind == "kit_standards")) == 21
    assert [(d["kind"], d["status"]) for d in state(env)["due"]] == [("weekly", "ok"), ("monthly", "ok")]


def test_abort_returns_the_device_and_frees_the_lease(env):
    view = calibrate(env)
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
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
    assert "Ответ ВАЦ потерян" in after["session"]["error"]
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
    post(env, session_path(after, "/abort"), {"version": after["session"]["version"]})   # the way out is open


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
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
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
    post(env, session_path(view, "/abort"), {"version": version})
    refused = post(env, session_path(view, "/abort"), {"version": version}, expect=409)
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
    view = post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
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
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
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
    assert refused["detail"]["code"] == "recovery_required" and "Восстановить" in refused["detail"]["message"]
    refused = post(env, "/sessions", expect=409)
    assert refused["detail"]["code"] == "recovery_required"
    post(env, session_path(view, "/abort"), {"version": view["session"]["version"]})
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
    # «Измерить заново»: a new item of the same position decides by itself again.
    env["stub"].dut_vswr = 1.6   # above norm + U — брак
    measure(env, state(env), target)
    env["stub"].drive()
    new = state(env)["session"]["items"][-1]
    assert new["verdict"]["code"] == "fail" and new["verdict"]["final"] and new["connections_total"] == 1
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
    assert response.status_code == 200, response.text
    passport = response.json()
    assert re.fullmatch(r"\d\d\.\d\d\.\d{4}-[0-9A-F]{6}", passport["adhoc"]["number"])
    assert passport["product"]["factory_number"] is None and passport["certificate"]["order_number"] == ""
    assert passport["verdict"] == "fail" and passport["checks"][0]["measurement"]["verdict_manual"]
    assert [row["value"] for row in passport["certificate"]["parameters"]] == ["SMA-C174P", "SMA-C316F", "0,15", "RG-316"]
    # Two connections (first and the re-measure) — their spread goes into the passport (СТО-002 изм. 1 к ред. 3, 12.4.3).
    assert passport["checks"][0]["measurement"]["vswr_spread"] == pytest.approx(max(peaks) - min(peaks))


def test_adhoc_without_a_defined_norm_is_measured_and_the_controller_decides(env, monkeypatch):
    """Норма КСВН сборки не определена (владелец 03.12.2026): замер не отклоняется — ВАЦ пишет развёртку и пик, вердикт
    «норма не определена — решает контролёр», «Принять» / «Брак» — как у «на границе»."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "КСВ": ""}, ADHOC_ROWS[1])
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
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
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    refused = post(env, session_path(view, "/plan"), {"target": target})
    assert refused["refusal"]["code"] == "adapter_uncharacterized"
    assert refused["refusal"]["message"].startswith("Сначала померьте переход СИ.031 (SMA вилка – SMA вилка)")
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
        name="Переходник SMA male–SMA male", text="SMA вилка – SMA вилка", characterized=True)]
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


def test_refused_phases_are_retaken_in_flex_and_monthly_checks(env):
    view = calibrate(env)
    stub = env["stub"]
    start_old_flex(env)
    check = state(env)["session"]["checks"][0]
    for connected, corrupt in ((("load",), 1), (("load",), 0), (("load",), 0), (("thru",), 1), (("thru",), 0),
                               (("thru",), 0)):
        stub.connected, stub.corrupt = connected, corrupt
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
    assert state(env)["session"]["checks"][0]["status"] == "passed"
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    stub.drive()
    check = state(env)["session"]["checks"][1]
    corrupted, sweeps = False, 0
    while (pending := [p for p in state(env)["session"]["checks"][1]["phases"] if p["status"] == "pending"]):
        phase = pending[0]
        stub.connected = ("kit", next(s for s in KIT if s["type"] == phase["key"].split("_")[0].upper()))
        if (phase["key"], phase["connection_no"]) == ("open_p1", 2) and not corrupted:
            stub.corrupt, corrupted = 1, True   # refused once: OPEN, connection 2 is taken again
        view = state(env)
        post(env, session_path(view, f"/checks/{check['id']}/next"), {"version": view["session"]["version"]})
        stub.drive()
        sweeps += 1
    assert corrupted and sweeps == 22
    phases = state(env)["session"]["checks"][1]["phases"]
    assert all(p["result_text"] and "годен" in p["result_text"] for p in phases), phases
    assert phases[6]["result_text"].startswith("|Г| ") and phases[0]["result_text"].startswith("Δ отражения")
    assert all(p["result_text"] for p in state(env)["session"]["checks"][0]["phases"])
    assert state(env)["session"]["checks"][1]["status"] == "passed"


def test_a_bench_session_idle_for_twelve_hours_frees_the_instrument(env):
    calibrate(env)
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert state(env)["session"] is None
    with env["sessions"]() as session:
        assert session.scalar(select(VnaSessionRow.state)) == "aborted"
    assert post(env, "/sessions")["session"]["status"] == "open"



def test_bench_gets_never_open_the_writing_unit_of_work_unless_a_recovery_is_due(env, monkeypatch):
    """The 2 s poll of /state, the journal, the target list and a passport read on the read-only unit of work: the
    writer (production write lock) opens only for a session that really is due for recovery."""
    calibrate(env)
    opened = []
    real = app.state.production_uow_factory
    monkeypatch.setattr(app.state, "production_uow_factory", lambda: opened.append(1) or real())
    for _ in range(3):
        assert state(env)["session"] is not None
    for tail in ("/history", "/targets"):
        response = env["admin"].get(URL + tail)
        assert response.status_code == 200, response.text
    assert opened == []
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert state(env)["session"] is None   # the idle session was closed by the lazy watchdog, on the writer
    assert opened
    opened.clear()
    assert state(env)["session"] is None
    assert opened == []


def run_monthly(env, check_id, standard_for=lambda kind: kind, stop=None):
    """Sweep pending monthly phases; `standard_for` says which standard is really connected; `stop(phase)` pauses."""
    stub = env["stub"]
    while (pending := [p for c in state(env)["session"]["checks"] if c["id"] == check_id
                       for p in c["phases"] if p["status"] == "pending"]):
        phase = pending[0]
        if stop and stop(phase):
            return phase
        kind = standard_for(phase["key"].split("_")[0].upper())
        stub.connected = ("kit", next(s for s in KIT if s["type"] == kind))
        view = state(env)
        post(env, session_path(view, f"/checks/{check_id}/next"), {"version": view["session"]["version"]})
        stub.drive()
    return None


def start_monthly(env):
    view = state(env)
    post(env, session_path(view, "/checks"), {"version": view["session"]["version"], "kind": "monthly"})
    env["stub"].drive()
    return state(env)["session"]["checks"][-1]["id"]


def test_monthly_check_restarts_whole_after_a_recalibration_and_journals_every_standard(env):
    calibrate(env)
    check_id = start_monthly(env)
    phase = run_monthly(env, check_id, stop=lambda p: p["key"] == "short_p1")
    assert phase is not None
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert_calibrated(env, state(env))
    check = next(c for c in state(env)["session"]["checks"] if c["id"] == check_id)
    assert [p["status"] for p in check["phases"]][:3] == ["pending"] * 3   # OPEN p1 is measured again
    assert run_monthly(env, check_id) is None
    with env["sessions"]() as session:
        steps = session.scalar(select(VnaSessionRow.steps))
        assert any("проверка начата заново" in s.get("label", "") for s in steps)
        note = session.scalar(select(VnaCheckRow.note).where(VnaCheckRow.kind == "kit_standards"))
        assert note.count(";") == 6 and "OPEN-F п.1" in note and "MA6666A" in note   # all seven standards


def test_monthly_check_fails_when_only_open_fails(env):
    calibrate(env)
    check_id = start_monthly(env)
    run_monthly(env, check_id, standard_for=lambda kind: "LOAD" if kind == "OPEN" else kind)
    check = next(c for c in state(env)["session"]["checks"] if c["id"] == check_id)
    assert check["status"] == "failed"
    assert check["phases"][-1]["status"] == "passed"   # the last phase (the thru) itself is good
    with env["sessions"]() as session:
        assert session.scalar(select(VnaCheckRow.passed).where(VnaCheckRow.kind == "kit_standards")) is False


def test_a_direct_open_after_twelve_idle_hours_is_not_blocked(env):
    calibrate(env)
    env["clock"].now += timedelta(hours=12, minutes=1)
    control_heartbeat(env["agent"])
    assert post(env, "/sessions")["session"]["status"] == "open"   # no state read in between


def _history_row(env, task, position, factory_number, measured_at, verdict, max_vswr, inspector, attempt=1, instrument=None):
    from decimal import Decimal

    from app.modules.production.infrastructure import ProductionSerialRow, ProductionVswrMeasurementRow
    serial_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionSerialRow(id=serial_id, serial_number=f"{task}-{position:04d}", task_id=env["task"][task],
                    position=position, status="В работе", item_serial=position if factory_number else None, factory_number=factory_number,
                    product_designation=factory_number.rsplit(".", 2)[1] if factory_number else None))
        session.flush()
        session.add(ProductionVswrMeasurementRow(
            id=uuid4(), serial_id=serial_id, attempt=attempt, instrument_id=instrument or UUID(S2_INSTRUMENT),
            band_from_mhz=Decimal(1), band_to_mhz=Decimal(6000), max_vswr=Decimal(str(max_vswr)), max_vswr_mhz=Decimal(1200),
            norm={}, norm_vswr_max=Decimal("1.5"), verdict=verdict, verdict_manual=False, verdict_reason="",
            inspector_id=uuid4(), inspector_name=inspector, measured_at=measured_at, file_name="a.s2p", content=b"x",
            points=2, file_meta={}, trace=[]))
        session.commit()


def test_history_lists_the_bench_measurements_newest_first_and_filters_by_moscow_day(env):
    from app.modules.production.infrastructure import ProductionTaskRow
    env["task"] = {}
    with env["sessions"]() as session:
        for number, item, project in (("ИС-1", "КБ1", "831К."), ("ИС-2", "КБ2", "708К.")):
            task_id = uuid4()
            env["task"][number] = task_id
            session.add(ProductionTaskRow(id=task_id, number=number, source_idempotency_key=number, source_fingerprint="x",
                        version=1, created_at=env["clock"].now, project=project, item=item, name=f"Кабель {item}", quantity=3,
                        status="Запущено", launched_by="Admin"))
        session.commit()
    day = datetime(2026, 11, 27, 9, 0, tzinfo=__import__("datetime").timezone.utc)
    _history_row(env, "ИС-1", 1, "FRX.831К.КБ1.1", day, "pass", 1.27, "Иванов")
    _history_row(env, "ИС-1", 2, "FRX.831К.КБ1.2", day + timedelta(hours=1), "fail", 2.4, "Петров")
    _history_row(env, "ИС-2", 1, None, day + timedelta(days=2), "pass", 1.1, "Иванов")
    _history_row(env, "ИС-2", 2, "FRX.708К.1.2", day + timedelta(days=3), "pass", 1.2, "Иванов", instrument=env["ids"]["dut"])
    rows = env["admin"].get(URL + "/history").json()["rows"]
    assert [r["serial_number"] for r in rows] == ["ИС-2-0001", "ИС-1-0002", "ИС-1-0001"]   # other instrument's row is absent
    assert rows[1]["factory_number"] == "FRX.831К.КБ1.2" and rows[1]["verdict"] == "fail"
    assert rows[1]["max_vswr"] == 2.4 and rows[1]["operator"] == "Петров" and rows[1]["project"] == "831К." and rows[1]["item"] == "КБ1"
    assert rows[0]["factory_number"] is None
    assert set(rows[1]) == {"id", "measured_at", "factory_number", "serial_number", "product", "item", "project", "task_number",
                            "position", "attempt", "verdict", "max_vswr", "max_vswr_mhz", "norm_vswr_max", "operator"}
    assert rows[1]["task_number"] == "ИС-1" and rows[1]["position"] == 2 and rows[1]["norm_vswr_max"] == 1.5
    one_day = env["admin"].get(URL + "/history", params={"date_from": "2026-11-27", "date_to": "2026-11-27"}).json()
    assert len(one_day["rows"]) == 2 and not one_day["truncated"]
    assert env["admin"].get(URL + "/history", params={"date_from": "2026-11-28"}).json()["rows"][0]["serial_number"] == "ИС-2-0001"
    assert env["admin"].get(URL + "/history", params={"date_from": "2026-12-01", "date_to": "2026-11-01"}).status_code == 422


def test_resolve_finds_the_item_by_factory_number_in_latin_and_reports_unknown(env):
    from app.modules.production.infrastructure import ProductionSerialRow, ProductionTaskRow
    task_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="ИС-9", source_idempotency_key="r", source_fingerprint="x", version=1,
                    created_at=env["clock"].now, project="831К.", item="КБ1", name="Кабель", quantity=3, status="Запущено",
                    launched_by="Admin"))
        session.flush()
        session.add(ProductionSerialRow(id=uuid4(), serial_number="ИС-9-0003", task_id=task_id, position=3, status="В работе",
                    item_serial=3, factory_number="FRX.831К.КБ1.3", product_designation="КБ1"))
        session.commit()
    for query in ("FRX.831К.КБ1.3", "frx.831k.kb1.3"):
        found = post(env, "/resolve", {"query": query})["candidates"]
        assert [(c["kind"], c["position"], c["serial"]) for c in found] == [("assembly", 3, "FRX.831К.КБ1.3")]
    assert post(env, "/resolve", {"query": "FRX.831К.КБ1.9"})["candidates"] == []


def test_resolve_finds_an_instrument_of_any_category_and_refuses_an_ambiguous_bare_number(env):
    """Renumbering 04.12.2026: СИ, ИО and ВО number their own sequences. A bare number finds whichever card has it, a
    prefix (typed in any case or with Latin «C/B/O») finds that card, two cards under one bare number are refused."""
    with env["sessions"]() as session:
        for number, kind, category in (("СИ.045", "Средство измерений", "СИ"), ("ВО.045", "Принадлежность", "ВО"),
                                       ("ИО.007", "Средство измерений", "ИО"), ("ВО.012", "Принадлежность", "ВО")):
            session.add(ProductionInstrumentRow(id=uuid4(), version=1, inventory_number=number, name=f"Запись {number}",
                        instrument_type="Оснастка", kind=kind, category=category, status="Не используется",
                        parent_id=None, serial_number=""))
        session.commit()

    def numbers(query):
        return [c["number"] for c in post(env, "/resolve", {"query": query})["candidates"] if c["kind"] == "instrument"]

    assert numbers("7") == ["ИО.007"] and numbers("12") == ["ВО.012"] and numbers("012") == ["ВО.012"]
    assert numbers("во.12") == ["ВО.012"] and numbers("BO.012") == ["ВО.012"] and numbers("CИ.45") == ["СИ.045"]
    assert numbers("ИО.7") == ["ИО.007"] and numbers("ВО.045") == ["ВО.045"] and numbers("99") == []
    refused = post(env, "/resolve", {"query": "45"}, expect=409)["detail"]
    assert refused["code"] == "ambiguous_number" and refused["message"] == "45: СИ.045 или ВО.045 — уточните номер с префиксом"


def test_a_bare_number_prefers_the_live_card_over_a_previous_number(env):
    """0241: СИ.055 стал ВО.001, а ВО.055 — другая живая запись. Пока этикетки не перепечатаны, «55» может значить и
    прежний СИ.055, поэтому любой голый номер, совпавший с прежним, — отказ, в котором названы все смыслы; молча
    берётся только одна живая запись без прежних совпадений. Номер с префиксом находит запись и по истории."""
    from app.modules.production.instrument_number_history import record_number_change
    when = datetime(2026, 12, 4)
    with env["sessions"]() as session:
        ids = {}
        for number in ("ВО.001", "ВО.055", "ВО.002", "СИ.060", "ВО.060"):
            ids[number] = uuid4()
            kind, category = ("Средство измерений", "СИ") if number.startswith("СИ") else ("Принадлежность", "ВО")
            session.add(ProductionInstrumentRow(id=ids[number], version=1, inventory_number=number, name=f"Запись {number}",
                        instrument_type="Оснастка", kind=kind, category=category, status="Не используется",
                        parent_id=None, serial_number=""))
        session.flush()
        record_number_change(session, ids["ВО.001"], "СИ.055", "ВО.001", renamed_at=when, actor="Перенумерация ИО/ВО")
        record_number_change(session, ids["ВО.002"], "СИ.056", "ВО.002", renamed_at=when, actor="Перенумерация ИО/ВО")
        record_number_change(session, ids["ВО.002"], "ИО.060", "СИ.056", renamed_at=when, actor="Перенумерация ИО/ВО")
        session.commit()

    def numbers(query):
        return [c["number"] for c in post(env, "/resolve", {"query": query})["candidates"] if c["kind"] == "instrument"]

    assert numbers("ВО.055") == ["ВО.055"] and numbers("СИ.055") == ["ВО.001"] and numbers("си.55") == ["ВО.001"]
    assert numbers("1") == ["ВО.001"]  # одна живая запись, прежних совпадений нет
    for query, message in (("55", "55: ВО.055 или прежний СИ.055 (теперь ВО.001) — уточните номер с префиксом"),
                           ("56", "56: прежний СИ.056 (теперь ВО.002) — уточните номер с префиксом")):
        refused = post(env, "/resolve", {"query": query}, expect=409)["detail"]
        assert (refused["code"], refused["message"]) == ("ambiguous_number", message)
    refused = post(env, "/resolve", {"query": "60"}, expect=409)["detail"]
    assert refused["code"] == "ambiguous_number"
    assert refused["message"] == "60: СИ.060 или ВО.060 или прежний ИО.060 (теперь ВО.002) — уточните номер с префиксом"


@pytest.mark.parametrize("permissions,status", [({"quality": "edit"}, 200), ({"quality": "view"}, 403), ({"production": "edit"}, 403), ({}, 403)])
def test_history_follows_the_bench_right(env, monkeypatch, permissions, status):
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Наблюдатель", department="ОТК"), email="viewer@example.test",
        roles=frozenset(), permissions=permissions))
    assert env["admin"].get(URL + "/history").status_code == status


def _adapter_assembly(env, monkeypatch, file_start_mhz=10.0, file_stop_mhz=18000.0):
    """A КБ whose side А (N розетка) goes to the cable of port 1 through stand adapter СИ.020 (3,5 мм розетка – N вилка),
    characterised on the old «ОТК — переход» grid (10 МГц, step 11,24375 МГц); side Б (SMA розетка) mates the cable end."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    adapter_id, task_id, operation_id = uuid4(), uuid4(), uuid4()
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    adapter = RfAsset(adapter_id, "СИ.020", RfDetails((plan_port("3.5mm", False), plan_port("N", True)), "adapter", True,
                                                      "Паспорт", 0), 1, characterization_file_id=uuid4())
    chains = plan_connections(vna, (plan_port("N", False), plan_port("SMA", False)), [cable, acm, adapter], (0.001, 6))
    assert chains["status"] == "qualified" and [len(c["after_calibration"]) for c in chains["measurement_connections"]] == [1, 0]
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    step = 11.24375
    frequencies = [(file_start_mhz + step * i) * 1e6 for i in range(int((file_stop_mhz - file_start_mhz) / step + 1e-9) + 1)]
    content = (f"! S2VNA Planar S50180 ВАЦ №{SERIAL} {env['clock'].now:%Y-%m-%d}\n".encode()
               + touchstone(frequencies, [complex(0.01)] * len(frequencies), [complex(0.999)] * len(frequencies)))
    file_name = f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, СИ.020.s2p"
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter_id, version=1, inventory_number="СИ.020",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="A20"))
        session.add(ProductionTaskRow(id=task_id, number="VNA-2", source_idempotency_key="vna-2", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ2", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        RfRepository(session).save(adapter_id, RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт",
                                                         norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=adapter_id, kind="Прочее", file_name=file_name,
                    content=content, uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    return task_id, adapter_id, content, file_name, plan_data


def deepcopy(value):
    from copy import deepcopy as copy
    return copy(value)


def _measure_adapter_assembly(env, task_id):
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        profile, adapters = row.snapshot["profile"], row.snapshot["assembly"]["adapters"]
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        return profile, adapters, plan, item, record.file_name, record.file_meta["capture_settings"], bytes(record.content)


def test_an_assembly_through_a_stand_adapter_is_measured_without_it_and_keeps_its_file(env, monkeypatch):
    """СТО 6.3, 12.5 (изм. 1 к ред. 2): the КБ session keeps its А.2 grid (1…6000 МГц); the adapter file of the old
    10 МГц grid is interpolated phase-safe and held 10→1 МГц, the adapter removed by T-matrices, and the record carries
    the file, its SHA-256 and that evidence (12.5.4)."""
    import hashlib

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    profile, adapters, plan, item, record_name, settings, record = _measure_adapter_assembly(env, task_id)
    assert (profile["start_hz"], profile["stop_hz"], profile["points"]) == (1e6, 6000e6, plan_data["profile"]["points"])
    assert [(a["inventory_number"], a["side"], a["reversed"], a["file_name"], a["correction"]) for a in adapters] == [
        ("СИ.020", "left", False, file_name, True)]
    assert adapters[0]["sha256"] == hashlib.sha256(content).hexdigest()
    assert "интерполяция Re/Im" in adapters[0]["evidence"] and "удержание 10→1 МГц" in adapters[0]["evidence"]
    assert plan["refusal"] is None and "через переход СИ.020 — поправку вносит ERP" in plan["connection_hint"]
    assert item["verdict"]["code"] == "pass", item
    assert record_name.endswith("без переходов стенда.s2p") and settings["deembedding"] == "T-matrix"
    assert settings["adapter_notes"] == []
    assert [(a["inventory_number"], a["file_name"], a["sha256"], a["correction"]) for a in settings["adapters"]] == [
        ("СИ.020", file_name, hashlib.sha256(content).hexdigest(), True)]
    assert f"sha256={hashlib.sha256(content).hexdigest()}" in record.decode() and "удержание 10→1 МГц" in record.decode()
    # 10.7: the КБ mated the adapter's N side; the cable–adapter joint is counted with the first connection.
    assert matings(env, adapter_id) == 2


def test_an_adapter_file_that_misses_the_band_never_blocks_the_assembly(env, monkeypatch):
    """Coordinator 01.12.2026: an adapter file that cannot correct the КБ band never blocks the measurement — the КБ is
    measured with the adapter, conservatively, and the record and the screen say why the correction is missing."""
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch, file_stop_mhz=3000)
    profile, adapters, plan, item, record_name, settings, record = _measure_adapter_assembly(env, task_id)
    note = "поправка на переход СИ.020 не внесена: переход СИ.020 пригоден до 2,99 ГГц, а полоса изделия — до 6 ГГц (СТО 12.5.3)"
    assert [(a["correction"], a["file_name"]) for a in adapters] == [(False, file_name)]
    assert note in plan["connection_hint"]
    assert item["verdict"]["code"] in ("pass", "border", "fail") and note in item["verdict"]["reason"]
    assert "deembedding" not in settings and settings["adapter_notes"][0] == note
    # Review #1082: the adapter left in the КБ widens U by its worst |Γ| — here from its norm (the file stops at 3 ГГц).
    assert settings["adapter_notes"][1].startswith("U расширена на ±") and "СИ.020 |Γ| ≤ 0,0476 (норма)" in settings["adapter_notes"][1]
    assert settings["uncertainty_extra"] > 0 and settings["uncertainty_extra_reason"] == settings["adapter_notes"][1]
    assert not record_name.endswith("без переходов стенда.s2p")
    assert matings(env, adapter_id) == 2


def _si_grid_session(env, start_hz=None):
    """A session opened without a КБ and calibrated on the СИ grid «ОТК — переход» (СТО ред. 3, прил. А.1): 1 МГц –
    18 ГГц, 2001 points, step 9,0 МГц; `start_hz` — an older grid (10 МГц, 1601 points, as on 01.12.2026)."""
    post(env, "/sessions")
    if start_hz is not None:
        with env["sessions"]() as session:
            row = session.scalar(select(VnaSessionRow))
            row.snapshot = {**row.snapshot, "profile": {**row.snapshot["profile"], "start_hz": start_hz, "points": 1601}}
            session.commit()
    env["stub"].drive()
    return calibrate_from_waiting(env, state(env))


def test_an_assembly_is_measured_in_a_session_calibrated_on_the_si_grid(env, monkeypatch):
    """СТО ред. 3 (owner 01.12.2026, Р-3): no new session for a КБ when the calibrated СИ grid covers its whole band
    (from 1 МГц — no «от 10 МГц» floor) and the grid step meets А.2; the adapter removed on the session grid (its
    10 МГц file interpolated and held 10→1 МГц)."""
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 20.0   # a short КБ: А.2 allows 20 МГц, the grid steps 9,0 МГц
    view = _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None and plan["band_mhz"] == [1.0, 6000.0], plan
    assert "через переход СИ.020 — поправку вносит ERP" in plan["connection_hint"]
    assert "не измерялось" not in plan["connection_hint"]
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and "не измерялось" not in (item["verdict"]["reason"] or ""), item
    # The КБ's own screen went onto S2VNA before its sweep (owner 01.12.2026: not the adapter screen): the КБ norm line
    # over its whole band, scaled 1,00…norm + 0,30.
    def applied():
        with env["sessions"]() as session:
            return [s["args"]["screen"] for s in session.scalar(select(VnaSessionRow.steps)) if s["op"] == "apply_screen"][-1]
    screen = applied()
    swr = [t for t in screen["traces"] if t["format"] == "SWR"]
    assert screen["title"] == "КСВН сборки ≤ 1,5 по ЭТК"
    assert {(l["start_hz"], l["stop_hz"], l["start_value"]) for t in swr for l in t["limits"]} == {(1e6, 6000e6, 1.5)}
    assert {(t["scale"]["rlev"], t["scale"]["pdiv"]) for t in swr} == {(1.0, 0.08)}   # 1,00…1,80
    # Back to a СИ item: its own adapter screen is applied again (its norm, not the КБ's).
    measure(env, state(env))
    env["stub"].drive()
    screen = applied()
    assert screen["title"].startswith("СИ.035") and "ЭТК" not in screen["title"]
    assert all(l["start_value"] != 1.5 for t in screen["traces"] for l in t["limits"])
    with env["sessions"]() as session:
        record = session.scalar(select(ProductionVswrMeasurementRow))
        assert (float(record.band_from_mhz), float(record.band_to_mhz)) == (1.0, 6000.0)
        assert "bandNote" not in record.norm
        settings = record.file_meta["capture_settings"]
        assert "band_note" not in settings and settings["deembedding"] == "T-matrix"
        assert [(a["inventory_number"], a["correction"]) for a in settings["adapters"]] == [("СИ.020", True)]
        assert "удержание 10→1 МГц" in settings["adapters"][0]["evidence"]
    assert matings(env, adapter_id) == 2


@pytest.mark.parametrize("change,message,start_hz", [
    (dict(target_step_mhz=8.5), "Шаг калибровки сеанса 8,9995 МГц крупнее шага по прил. А.2 для этой КБ 8,5 МГц", None),
    (dict(target_step_mhz=20.0, band_mhz=[1.0, 18500.0]), "не покрывает полосу нормы КБ от 1 до 18500 МГц", None),
    # Р-3: no «от 10 МГц» floor — a grid from 10 МГц does not serve a КБ normed from 1 МГц.
    (dict(target_step_mhz=20.0), "Калибровка сеанса 10–18000 МГц не покрывает полосу нормы КБ от 1 до 6000 МГц", 10e6),
])
def test_an_assembly_in_a_si_grid_session_is_refused_when_the_grid_does_not_serve_it(env, monkeypatch, change, message,
                                                                                    start_hz):
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"].update(change)
    view = _si_grid_session(env, start_hz)
    plan = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1)})
    assert plan["refusal"] and message in plan["refusal"]["message"], plan
    # Owner 02.12.2026: «другая калибровка» — the bench offers it; a too coarse step says which step it needs.
    assert plan["refusal"]["code"] == "other_calibration"
    assert plan.get("grid_step_mhz") == (change["target_step_mhz"] if "Шаг" in message else None)


def test_a_lost_screen_answer_is_retried_and_keeps_the_calibration(env):
    """Owner 01.12.2026: a lost answer on a harmless step (here the item's screen) does not end the session —
    «Повторить» re-reads the device and, with the calibration intact, runs the step again in the same session."""
    view = calibrate(env)
    with env["sessions"]() as session:
        check_id = session.scalar(select(VnaSessionRow.calibration_check_id))
    env["stub"].errors["apply_screen"] = "ВАЦ не ответил за 45 с на «apply_screen»; результат неизвестен"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    del env["stub"].errors["apply_screen"]
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"], view["session"]
    assert view["session"]["items"][0]["verdict"]["code"] == "pass"
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        assert row.calibration_check_id == check_id   # the same calibration, no new one
        assert [s["item"]["kind"] for s in row.steps if s["op"] == "device_status"].count("retry_check") == 1
    # The calibration gone meanwhile («Кор» lost): the re-read refuses and the strict path stays.
    env["stub"].errors["apply_screen"] = "ВАЦ не ответил"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    del env["stub"].errors["apply_screen"]
    env["stub"].lost_correction = ("S21",)
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and not view["session"]["can_retry"]
    assert "повторить нельзя" in view["session"]["error"] and "Восстановить" in view["session"]["error"]


def test_a_lost_answer_during_calibration_still_recovers_strictly(env):
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)
    env["stub"].errors["acm_calibrate"] = "ВАЦ не ответил за 120 с на «acm_calibrate»; результат неизвестен"
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and not view["session"]["can_retry"]
    refused = post(env, session_path(view, "/retry"), {"version": view["session"]["version"]}, expect=409)["detail"]
    assert refused["code"] == "stale" and "Восстановить" in refused["message"]


def test_stand_adapters_are_judged_again_before_every_assembly_sweep(env, monkeypatch):
    """Review #1082: the adapter's validity (12 months / 100 matings / 13.1) is checked before every КБ sweep, not only
    at session opening: an adapter that lost its validity meanwhile stays in the КБ, uncorrected, with U widened."""
    from app.workflows import vna_bench_api as bench_api

    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    monkeypatch.setattr(bench_api, "_adapter_file_problem",
                        lambda *args: "после замера перехода СИ.020 — 100 сочленений, контроль — каждые 100 (СТО 15.3)")
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert "поправка на переход СИ.020 не внесена: после замера перехода СИ.020 — 100 сочленений" in item["verdict"]["reason"]
    with env["sessions"]() as session:
        from app.modules.production.infrastructure import ProductionVswrMeasurementRow
        settings = session.scalar(select(ProductionVswrMeasurementRow)).file_meta["capture_settings"]
    assert [a["correction"] for a in settings["adapters"]] == [False] and settings["uncertainty_extra"] > 0


def test_a_lost_capture_still_counts_its_matings(env):
    view = calibrate(env)
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    measure(env, view)
    env["stub"].drive()
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    del env["stub"].errors["capture"]
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"]})
    env["stub"].drive()
    assert state(env)["session"]["items"][0]["verdict"]["code"] == "pass"
    # 10.7: the calibration, the lost sweep (it mated the item all the same) and the repeated one.
    assert matings(env, env["ids"]["cable1"]) == 1 + 2


def test_selecting_an_item_puts_its_screen_on_the_vna_before_measuring(env, monkeypatch):
    """Owner 01.12.2026: the item's screen goes onto S2VNA as soon as it is selected — the КБ's norm line and
    1,00…norm + 0,30, then a СИ's adapter screen — screen only, no sweep; nothing when uncalibrated or already shown."""
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 20.0

    def steps():
        with env["sessions"]() as session:
            return session.scalar(select(VnaSessionRow.steps))

    kb = dict(kind="assembly", task_id=str(task_id), position=1)
    si = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    post(env, "/sessions")
    env["stub"].drive()
    view = state(env)   # not calibrated yet: nothing is queued
    before = len(steps())
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": si})
    assert len(steps()) == before
    view = _si_grid_session_calibrate(env)
    before = len(steps())
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": kb})
    env["stub"].drive()
    added = steps()[before:]
    assert [s["op"] for s in added] == ["apply_screen"]   # the screen only, no sweep
    screen = added[0]["args"]["screen"]
    assert screen["title"] == "КСВН сборки ≤ 1,5 по ЭТК"
    assert {(t["scale"]["pdiv"], l["start_value"]) for t in screen["traces"] if t["format"] == "SWR" for l in t["limits"]} == {(0.08, 1.5)}
    view = state(env)
    assert view["session"]["state"] == "ready" and view["calibration"]["valid"]
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": kb})
    assert len(steps()) == before + 1   # the same screen is already there
    view = state(env)
    post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": si})
    env["stub"].drive()
    screen = steps()[-1]["args"]["screen"]
    assert steps()[-1]["op"] == "apply_screen" and screen["title"].startswith("СИ.035")
    assert all(l["start_value"] != 1.5 for t in screen["traces"] for l in t["limits"])


def _si_grid_session_calibrate(env):
    return calibrate_from_waiting(env, state(env))



def test_an_assembly_with_a_loss_above_its_norm_is_rejected_on_the_bench(env, monkeypatch):
    """0226 (владелец 01.12.2026): затухание выше нормы — брак на стенде, как КСВН: КСВН 1,02 годен, |S21| 0,9
    (0,92 дБ) при норме затухания 0,6 дБ (кабель 0,1 дБ/м × 0,5 м + 2 × 0,1·√6) — результат изделия «Брак»."""
    from copy import deepcopy

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow, ProductionVswrMeasurementRow
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_sessions import session_plan

    plan_data, _ = session_plan("acm")
    plan_data = deepcopy(plan_data)
    plan_data["profile"]["norm"].update(cable={"name": "RG-316", "lossDbM": 0.1}, lengthM=0.5,
                                        ends=[{"side": "A", "article": "SMA-1"}, {"side": "B", "article": "SMA-2"}])
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-2", source_idempotency_key="vna-loss", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ1", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: deepcopy(plan_data["profile"]["norm"]))
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    post(env, session_path(view, "/plan"), {"target": target})
    env["stub"].dut_s21 = 0.9
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["code"] == "fail"
    with env["sessions"]() as session:
        row = session.scalars(select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.measured_at.desc())).first()
        assert (row.verdict, row.loss_verdict, float(row.loss_norm_db)) == ("pass", "fail", 0.6)
        assert float(row.loss_peak_db) == pytest.approx(0.915, abs=1e-3)


def test_the_full_grid_is_2001_points_and_finer_on_request_and_resolve_finds_an_adapter_by_its_serial(env, monkeypatch):
    """Owner 02.12.2026: 1601 points (11,25 МГц) refused a 1 m КБ by прил. А.2 — the full grid is 2001 points by default
    and as fine as the chosen КБ needs on request; the maker's serial on an adapter body finds its card."""
    _adapter_assembly(env, monkeypatch)
    view = post(env, "/sessions")
    assert view["session"]["profile"]["points"] == 2001 and view["session"]["profile"]["kind"] == "adapter"
    assert (view["session"]["profile"]["start_mhz"], view["session"]["profile"]["stop_mhz"]) == (1.0, 18000.0)
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    view = post(env, "/sessions", {"step_mhz": 8.0})
    assert view["session"]["profile"]["points"] == 2251   # 17 999 МГц / 8 МГц → 2250 steps
    found = post(env, "/resolve", {"query": "a20"})["candidates"]
    assert [(c["kind"], c["number"]) for c in found] == [("instrument", "СИ.020")]


def test_the_operator_puts_another_stand_adapter_of_the_same_kind_on_a_port(env, monkeypatch):
    """Owner 02.12.2026: the planner put one adapter on port 1, the operator had another (N8B140) there — the port picker
    takes any adapter of the same kind, the correction uses the chosen one; a port without an adapter or an adapter of
    another kind is refused in words."""
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=other, version=1, inventory_number="СИ.021",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="N8B999"))
        session.flush()
        RfRepository(session).save(other, RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт", norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=other, kind="Прочее",
                    file_name=file_name.replace("СИ.020", "СИ.021"), content=content, uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    view = calibrate_from_waiting(env, state(env))
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    planned = post(env, session_path(view, "/plan"), {"target": target})
    assert [c["number"] for c in planned["adapter_choices"]["port1"]] == ["СИ.020", "СИ.021"]
    assert planned["adapter_choices"]["port2"] == [] and planned["adapters"][0]["number"] == "СИ.020"
    chosen = post(env, session_path(view, "/plan"), {"target": {**target, "port1": str(other)}})
    assert chosen["refusal"] is None and [a["number"] for a in chosen["adapters"]] == ["СИ.021"], chosen
    for wrong, words in (({"port2": str(other)}, "К порту 2 переход не ставится"),
                         ({"port1": str(uuid4())}, "Выбранный переход не подходит к порту 1")):
        refused = post(env, session_path(view, "/plan"), {"target": {**target, **wrong}})
        assert refused["refusal"] and words in refused["refusal"]["message"], refused
    measure(env, view, {**target, "port1": str(other)})
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["target"]["port1"] == str(other) and item["verdict"]["code"] == "pass", item
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow
    with env["sessions"]() as session:
        settings = session.scalar(select(ProductionVswrMeasurementRow)).file_meta["capture_settings"]
    assert [(a["inventory_number"], a["correction"]) for a in settings["adapters"]] == [("СИ.021", True)]
    assert matings(env, other) == 2 and matings(env, adapter_id) == 0


def _second_adapter(env, content, file_name, *, reversed_faces=False, days_old=0):
    """СИ.021 of the same kind as СИ.020 (3,5 мм розетка – N вилка), optionally with its interfaces in the other order
    or with a file of an older day."""
    other = uuid4()
    day = env["clock"].now - timedelta(days=days_old)
    if days_old:
        content = content.replace(f"{env['clock'].now:%Y-%m-%d}".encode(), f"{day:%Y-%m-%d}".encode())
        file_name = file_name.replace(f"{env['clock'].now:%d.%m.%Y}", f"{day:%d.%m.%Y}")
    faces = (port("N"), port(male=False)) if reversed_faces else (port(male=False), port("N"))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=other, version=1, inventory_number="СИ.021",
                    name="Переход коаксиальный 3,5 мм розетка – N вилка", instrument_type="Оснастка", kind="Принадлежность",
                    status="Действует", parent_id=None, serial_number="N8B998"))
        session.flush()
        RfRepository(session).save(other, RfDetails(faces, "adapter", True, "Паспорт", norm_id="adp1a-n-35"))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=other, kind="Прочее",
                    file_name=file_name.replace("СИ.020", "СИ.021"), content=content, uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return other


def _kb_session(env, task_id):
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    return calibrate_from_waiting(env, state(env))


def _run_adapters(env):
    """The stand adapters of every КБ run, in the order the runs were added."""
    with env["sessions"]() as session:
        steps = session.scalar(select(VnaSessionRow.steps))
    runs, seen = [], set()
    for entry in steps:
        item = entry.get("item") or {}
        if item.get("kind") == "assembly" and item.get("run_id") not in seen and item.get("assembly"):
            seen.add(item["run_id"])
            runs.append([(a["inventory_number"], a["reversed"], a["correction"]) for a in item["assembly"]["adapters"]])
    return runs


def test_the_mounted_adapters_stay_for_the_session_and_the_next_unit_takes_them(env, monkeypatch):
    """Review #1093 (H1): the adapters the operator mounted are the session's — «Измерить следующее» (a new unit, no
    port in its target) takes them: correction, matings and the record by the mounted adapter, not the planner's."""
    from app.modules.production.infrastructure import ProductionTaskRow, ProductionVswrMeasurementRow
    task_id, adapter_id, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    with env["sessions"]() as session:
        session.get(ProductionTaskRow, task_id).quantity = 2
        session.commit()
    other = _second_adapter(env, content, file_name)
    view = _kb_session(env, task_id)
    for wrong, code, words in (({"port1": str(uuid4())}, 404, "СИ не найдено"),
                               ({"port1": str(other), "port2": str(other)}, 422, "обоих портах")):
        refused = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], **wrong}, expect=code)
        assert words in str(refused["detail"]), refused
    view = post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port1": str(other)})
    assert view["session"]["ports"] == {"port1": str(other)}
    for position in (1, 2):
        target = dict(kind="assembly", task_id=str(task_id), position=position)
        planned = post(env, session_path(view, "/plan"), {"target": target})
        assert [a["number"] for a in planned["adapters"]] == ["СИ.021"], planned
        measure(env, state(env), target)
        env["stub"].drive()
        view = state(env)
    assert [runs[0][0] for runs in _run_adapters(env)] == ["СИ.021", "СИ.021"]
    with env["sessions"]() as session:
        records = session.scalars(select(ProductionVswrMeasurementRow)).all()
        assert [[a["inventory_number"] for a in r.file_meta["capture_settings"]["adapters"]] for r in records] == [["СИ.021"]] * 2
    assert matings(env, other) == 4 and matings(env, adapter_id) == 0


def test_a_chosen_adapter_with_its_sides_the_other_way_round_is_turned_and_corrected(env, monkeypatch):
    """Review #1093: an adapter of the same kind whose card lists its interfaces in the other order is turned (its file
    read from the other side) — still corrected."""
    task_id, _, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name, reversed_faces=True)
    view = _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    measure(env, view, {**target, "port1": str(other)})
    env["stub"].drive()
    planned = _run_adapters(env)[0][0]
    with env["sessions"]() as session:
        default = session.scalar(select(VnaSessionRow)).snapshot["assembly"]["adapters"][0]
    assert planned == ("СИ.021", not default["reversed"], True)
    verdict = state(env)["session"]["items"][0]["verdict"]
    assert verdict["code"] == "pass"
    # Owner 02.12.2026: the turned adapter is turned in the network S2VNA gets as well — the cross-check agrees.
    assert verdict["instrument_check"]["status"] == "ok", verdict["instrument_check"]


def test_a_chosen_adapter_with_an_expired_file_stays_in_the_assembly_without_correction(env, monkeypatch):
    """Review #1093: the operator's adapter is judged like the planner's — a file older than the 12-month control
    (СТО 15.3) gives no correction; the КБ is measured through it, U widened, the reason said."""
    task_id, _, content, file_name, _ = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name, days_old=400)
    view = _kb_session(env, task_id)
    planned = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1,
                                                                    port1=str(other))})
    assert planned["refusal"] is None and planned["adapters"][0]["number"] == "СИ.021"
    assert planned["adapters"][0]["characterized"] is False and "старше 12 мес." in planned["adapter_note"], planned


def test_a_kb_whose_step_needs_more_than_4001_points_gets_its_own_session(env, monkeypatch):
    """Review #1093 (M1): the full grid stops at 4001 points — a КБ whose прил. А.2 step needs more is calibrated on
    its own ETK band (no `grid_step_mhz`, the bench opens the КБ session)."""
    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    plan_data["profile"]["target_step_mhz"] = 4.0   # 17 999 МГц / 4 МГц → 4501 points
    view = _si_grid_session(env)
    plan = post(env, session_path(view, "/plan"), {"target": dict(kind="assembly", task_id=str(task_id), position=1)})
    assert plan["refusal"]["code"] == "other_calibration" and plan.get("grid_step_mhz") is None
    assert "больше 4001 точек" in plan["refusal"]["message"] and "нужна калибровка на полосе этой КБ" in plan["refusal"]["message"]
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/close"), {"version": view["session"]["version"]})
    env["stub"].drive()
    refused = post(env, "/sessions", {"step_mhz": 4.0}, expect=409)
    assert "больше 4001" in str(refused["detail"]), refused


# ---- permanent port adapters СИ.006 / СИ.007 (owner, 03.12.2026) ---------------------------------------------------------

def _stand_card(env, number, name, details, *, parent=None, thru_file=False, quantity=1):
    """A registry accessory with RF data; optionally with an ideal-thru «Замер ВАЦ» file valid today."""
    card_id = uuid4()
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=card_id, version=1, inventory_number=number, name=name,
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", parent_id=parent, serial_number="",
                    quantity=quantity))
        session.flush()
        RfRepository(session).save(card_id, details)
        if thru_file:
            points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=card_id, kind="Прочее",
                file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p",
                content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
                uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return card_id


def _port_adapters(env, *, on_cable=False):
    """СИ.006 / СИ.007: 3,5 мм вилка – розетка; children of the VNA, or each of its own port cable."""
    details = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    parents = [env["ids"]["cable1"], env["ids"]["cable2"]] if on_cable else [UUID(S2_INSTRUMENT)] * 2
    return [_stand_card(env, number, "Переход ADP1A-35M-35F", details, parent=parent)
            for number, parent in zip(("СИ.006", "СИ.007"), parents)]


def test_port_adapters_are_kept_in_the_snapshot_and_take_the_matings_instead_of_the_cables(env):
    one, two = _port_adapters(env)
    view = calibrate(env)
    with env["sessions"]() as session:
        cables = session.scalar(select(VnaSessionRow)).snapshot["cables"]
    # the female side sits on the cable, the outer 3,5 мм male end (interface 1 = end A) is the calibration plane
    assert [c["port_adapter"] for c in cables] == [
        dict(instrument_id=str(one), inventory_number="СИ.006", end="A"),
        dict(instrument_id=str(two), inventory_number="СИ.007", end="A")]
    ids = env["ids"]
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [1, 1, 0, 0]   # the АКМ on the plane
    measure(env, view)
    env["stub"].drive()
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [2, 2, 0, 0]   # the item on the plane


def test_a_port_adapter_bound_to_its_cable_card_is_found_too(env):
    one, two = _port_adapters(env, on_cable=True)
    calibrate(env)
    with env["sessions"]() as session:
        assert [c["port_adapter"]["instrument_id"] for c in session.scalar(select(VnaSessionRow)).snapshot["cables"]] == [
            str(one), str(two)]


def test_a_single_port_adapter_refuses_the_session_and_no_adapters_keep_the_cable_plane(env):
    details = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.006", "Переход ADP1A-35M-35F", details, parent=UUID(S2_INSTRUMENT))
    assert "один постоянный переход" in str(post(env, "/sessions", expect=409)["detail"])


def test_an_old_snapshot_without_port_adapters_still_counts_the_cable_ends(env):
    one, two = _port_adapters(env)
    view = calibrate(env)
    with env["sessions"]() as session:   # a session opened before 03.12.2026 has no `port_adapter` keys
        row = session.scalar(select(VnaSessionRow))
        row.snapshot = {**row.snapshot, "cables": [{k: v for k, v in c.items() if k != "port_adapter"}
                                                   for c in row.snapshot["cables"]]}
        session.commit()
    measure(env, view)
    env["stub"].drive()
    ids = env["ids"]
    assert [matings(env, i) for i in (one, two, ids["cable1"], ids["cable2"])] == [1, 1, 1, 1]


def test_a_sma_assembly_goes_through_a_35_ff_and_a_simple_sma_adapter_both_corrected(env, monkeypatch):
    """A SMA КБ never mates the 3,5 мм plane directly: СИ.050/009 (3,5 F–F) + a simple SMA adapter on each port, all
    corrected by their files; СИ.006/007 are inside the calibration — not in `adapters`, never corrected."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    permanent = _port_adapters(env)
    ff_details = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mm_details = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    stand = {number: _stand_card(env, number, "Переход", details, thru_file=True)
             for number, details in (("СИ.050", ff_details), ("СИ.051", ff_details), ("СИ.040", mm_details),
                                     ("СИ.041", mm_details))}
    plan_data, _ = session_plan("acm")
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    assets = [cable, acm]
    for key, number in zip(permanent, ("СИ.006", "СИ.007")):
        assets.append(RfAsset(key, number, RfDetails((plan_port("3.5mm", True), plan_port("3.5mm", False)), "adapter",
                                                     True, "Паспорт", 0), 1, parent_id=vna.id, number=number))
    for number, card_id in stand.items():
        ports = (plan_port("3.5mm", False),) * 2 if number in ("СИ.050", "СИ.051") else (plan_port("SMA", True),) * 2
        assets.append(RfAsset(card_id, number, RfDetails(ports, "adapter", True, "Паспорт", 0), 1,
                              characterization_file_id=uuid4(), number=number))
    chains = plan_connections(vna, (plan_port("SMA", False), plan_port("SMA", False)), assets, (0.001, 6))
    assert chains["status"] == "qualified", chains
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-P", source_idempotency_key="vna-p", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    _, adapters, plan, item, *_ = _measure_adapter_assembly(env, task_id)
    assert [(a["side"], a["order"], a["inventory_number"], a["correction"]) for a in adapters] == [
        ("left", 0, adapters[0]["inventory_number"], True), ("left", 1, adapters[1]["inventory_number"], True),
        ("right", 0, adapters[2]["inventory_number"], True), ("right", 1, adapters[3]["inventory_number"], True)]
    assert {a["inventory_number"] for a in adapters} == {"СИ.050", "СИ.051", "СИ.040", "СИ.041"}
    assert not {str(k) for k in permanent} & {a["instrument_id"] for a in adapters}
    assert "СИ.006 на порту 1" in plan["connection_hint"] and "СИ.007 на порту 2" in plan["connection_hint"]
    # Coordinator (#1112): S2VNA gets a network per port of the corrected adapters only — never СИ.006/007, which sit
    # inside the calibration.
    with env["sessions"]() as session:
        specs = [s["args"]["deembed"] for s in session.scalar(select(VnaSessionRow.steps))
                 if s["op"] == "apply_screen" and (s["args"].get("deembed") or {}).get("ports")]
    assert specs, "the КБ screen carries the S2VNA de-embedding of its stand adapters"
    loaded = {a["instrument_id"] for p in specs[-1]["ports"] for a in p["adapters"]}
    assert loaded == {a["instrument_id"] for a in adapters} and not loaded & {str(k) for k in permanent}
    ids = env["ids"]
    # 10.7: the joint cable–СИ.006 is permanent and not counted; the ACM and the first connection mate its outer end
    assert [matings(env, k) for k in (*permanent, ids["cable1"], ids["cable2"])] == [2, 2, 0, 0]
    assert item["verdict"]["code"] in ("pass", "border")


def _unconfirmed_sma_assembly(env, monkeypatch, norm_id, vswr_max=None):
    """Prod 03.12.2026 (ПЗ-0084): every simple SMA adapter's maker data are unconfirmed (no f_max). The plan goes
    СИ.050/051 (3,5 F–F, with files) + an unconfirmed SMA m–m СИ.054/055 (no file, `norm_id`). → (task id, stand ids,
    port adapter ids, chains). `vswr_max`: another КБ norm (1,5 by default) — the widened U leaves room for a pass."""
    built = _sma_assembly(env, monkeypatch, norm_id, vswr_max=vswr_max)
    return built["task_id"], built["stand"], built["permanent"], built["chains"]


def _sma_assembly(env, monkeypatch, norm_id, *, confirmed=False, vswr_max=None):
    """As `_unconfirmed_sma_assembly`; `confirmed` — СИ.054/055 have confirmed maker data (18 ГГц). The plan is built
    without the band rule (as before it), the bench judges the adapters itself. → its parts and the planner input."""
    from dataclasses import replace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.modules.production.vna_planner import RfAsset, plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import asset, fixture, port as plan_port
    from tests.production.test_vna_sessions import session_plan

    permanent = _port_adapters(env)
    ff_details = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    loose_ports = ((RfInterface("SMA", "вилка", "штырь", 50, 18, True, "Паспорт"),) * 2 if confirmed else
                   (RfInterface("SMA", "вилка", "штырь", 50, None, False, ""),) * 2)
    mm_details = (RfDetails(loose_ports, "adapter", True, "Паспорт", 0, norm_id=norm_id) if confirmed
                  else RfDetails(loose_ports, "adapter", False, norm_id=norm_id))
    stand = {number: _stand_card(env, number, "Переходник SMA–SMA S-311", details, thru_file=number in ("СИ.050", "СИ.051"))
             for number, details in (("СИ.050", ff_details), ("СИ.051", ff_details), ("СИ.054", mm_details),
                                     ("СИ.055", mm_details))}
    plan_data, _ = session_plan("acm")
    if vswr_max is not None:
        from tests.production.test_vna_sessions import derive_profile
        plan_data["profile"] = derive_profile(dict(status="ok", bandMhz=[1, 6000], vswrMax=vswr_max), length_m=1,
                                              velocity_factor=.7, max_points=200001, instrument_band_ghz=(.0001, 18))
    vna, cable, _ = fixture()
    cable = replace(cable, rf=replace(cable.rf, interfaces=(plan_port("N", True), plan_port("3.5mm", True))))
    acm = asset("auto_calibration", plan_port("3.5mm", False), plan_port("3.5mm", False))
    assets = [cable, acm]
    for key, number in zip(permanent, ("СИ.006", "СИ.007")):
        assets.append(RfAsset(key, number, RfDetails((plan_port("3.5mm", True), plan_port("3.5mm", False)), "adapter",
                                                     True, "Паспорт", 0), 1, parent_id=vna.id, number=number))
    for number, card_id in stand.items():
        rf = (RfDetails((plan_port("3.5mm", False),) * 2, "adapter", True, "Паспорт", 0) if number in ("СИ.050", "СИ.051")
              else mm_details)
        # The plan is built as if the norm covered the band; the bench judges the norm itself.
        asset_ = RfAsset(card_id, number, rf, 1, number=number, gamma_basis="" if confirmed else "норма")
        if confirmed and number in ("СИ.050", "СИ.051"):
            # as `vna_plan` reads the cards: the thru file 10 МГц – 18 ГГц corrects them, the norm ADP1A is theirs
            asset_ = replace(asset_, rf=replace(rf, norm_id="adp1a-35"), file_band_ghz=(0.01, 18),
                             characterization_file_id=uuid4())
        assets.append(asset_)
    chains = plan_connections(vna, (plan_port("SMA", False), plan_port("SMA", False)), assets, (0.001, 6))
    assert chains["status"] == "qualified" and not chains["problems"], chains
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-U", source_idempotency_key="vna-u", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    plan_data = {**plan_data, "status": "qualified", "chains": chains}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    monkeypatch.setattr(bench_api, "_task_etk", lambda *args: (None, {"current_revision": 3}, None))
    monkeypatch.setattr(bench_api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    return dict(task_id=task_id, stand=stand, permanent=permanent, chains=chains, vna=vna, assets=assets,
                plan_data=plan_data)


def test_a_sma_assembly_with_only_unconfirmed_simple_adapters_is_measured_without_their_correction(env, monkeypatch):
    """The unconfirmed SMA adapter is never corrected; its norm (ESCC 3402/003, up to 18 ГГц) widens U in the record."""
    task_id, stand, permanent, chains = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma")
    assert sorted(chains["unconfirmed_adapters"]) == sorted(str(stand[n]) for n in ("СИ.054", "СИ.055"))
    assert any(w.startswith("Переходник СИ.054 — данные производителя не подтверждены") for w in chains["warnings"])
    _, adapters, plan, item, _, settings, _ = _measure_adapter_assembly(env, task_id)
    by_number = {a["inventory_number"]: a for a in adapters}
    assert set(by_number) == {"СИ.050", "СИ.051", "СИ.054", "СИ.055"}
    assert by_number["СИ.050"]["correction"] and by_number["СИ.051"]["correction"]
    reason = "данные производителя не подтверждены — неопределённость расширена; предел частоты не указан"
    for number in ("СИ.054", "СИ.055"):
        simple = by_number[number]
        assert not simple["correction"] and simple["gamma_source"] == "норма" and simple["gamma_bound"] > 0
        assert simple["reason"] == reason
    note = f"поправка на переход СИ.054 не внесена: {reason}"
    assert note in settings["adapter_notes"] and note in plan["adapter_note"]
    assert settings["uncertainty_extra"] > 0 and settings["uncertainty_extra_reason"].startswith("U расширена на ±")
    assert "СИ.054 |Γ| ≤" in settings["uncertainty_extra_reason"] and "(норма)" in settings["uncertainty_extra_reason"]
    assert item["verdict"]["code"] in ("pass", "border", "fail") and note in item["verdict"]["reason"]
    assert not {str(k) for k in permanent} & {a["instrument_id"] for a in adapters}


def test_an_unconfirmed_adapter_whose_norm_misses_part_of_the_band_is_refused(env, monkeypatch):
    """Review #1140: a norm of MIL-PRF-55339/55 starts at 0,5 ГГц (and there is no file) — it cannot bound the adapter
    over a band from 1 МГц; the КБ session is refused instead of judging the rest of the band with no basis."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "mil-55339-55")
    refused = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}}, expect=409)["detail"]
    assert refused["code"] == "adapter_uncharacterized"
    assert refused["message"].startswith(
        "Переход стенда СИ.054: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма "
        "MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц — вклад перехода в КСВН не оценить")


def test_the_plan_gives_the_bench_refusal_for_a_confirmed_mil_55339_adapter(env, monkeypatch):
    """Planner == bench: a CONFIRMED SMA m–m whose norm (MIL-PRF-55339/55) starts at 0,5 ГГц and with no file stays
    uncorrected and unbounded below 0,5 ГГц. The bench refused it while the plan said «готово»; with the shared rule
    (`adapter_band`) the plan refuses with the very text the bench gives, and the bench gives it from the plan."""
    from app.modules.production.vna_planner import plan_connections
    from app.workflows import vna_bench_api as bench_api
    from tests.production.test_vna_planner import port as plan_port

    built = _sma_assembly(env, monkeypatch, "mil-55339-55", confirmed=True)
    assert built["chains"]["status"] == "qualified" and not built["chains"].get("unconfirmed_adapters")
    bench_refusal = post(env, "/sessions", {"assembly": {"task_id": str(built["task_id"])}}, expect=409)["detail"]
    assert bench_refusal["code"] == "adapter_uncharacterized"
    planned = plan_connections(built["vna"], (plan_port("SMA", False), plan_port("SMA", False)), built["assets"],
                               (0.001, 6), band_rule=True)
    assert planned["status"] == "blocked" and planned["problems"][:2] == planned["band_refusals"]
    assert [r.split(":")[0] for r in planned["band_refusals"]] == ["Переход стенда СИ.054", "Переход стенда СИ.055"]
    assert bench_refusal["message"] == planned["band_refusals"][0]
    assert "не покрыто 1 МГц–0,5 ГГц" in bench_refusal["message"]
    # the bench opened from the plan that refuses: the same code, the plan's reasons
    plan_data = {**built["plan_data"], "status": "blocked", "chains": planned}
    monkeypatch.setattr(bench_api, "vna_plan", lambda *args: deepcopy(plan_data))
    refused = post(env, "/sessions", {"assembly": {"task_id": str(built["task_id"])}}, expect=409)["detail"]
    assert refused == dict(refused, code="adapter_uncharacterized", message="; ".join(planned["band_refusals"]))


def test_a_pooled_card_file_neither_corrects_nor_bounds_a_stand_adapter(monkeypatch):
    """The registry binds a file to a card, never to one of its pieces: on a card of 3 pieces the bench takes the file
    neither for the correction nor for the |Γ| bound — with no norm the adapter is refused, naming the card."""
    from datetime import date
    from types import SimpleNamespace

    from app.modules.production.adapter_band import pooled_file_text
    from app.workflows import vna_bench_api as bench_api

    points = grid(dict(start_hz=1e6, stop_hz=6e9, points=201))
    file = SimpleNamespace(id=uuid4(), file_name="Замер ВАЦ S50180, АКМ, 01.12.2026, СИ.060.s2p",
                           content=touchstone(points, [0.05 + 0j] * len(points), [1 + 0j] * len(points)))
    monkeypatch.setattr(bench_api, "_latest_file", lambda _uow, _card_id: file)
    rf = RfDetails((port(), port()), "adapter", False)          # unconfirmed: never corrected, bounded by its file

    def judged(quantity):
        adapter = {}
        card = SimpleNamespace(id=uuid4(), inventory_number="СИ.060", quantity=quantity, name="Переход",
                               doc_designation="")
        bench_api._judge_adapter(None, adapter, card, rf, date(2026, 12, 4), (1e6, 6e9), points, None, "S50180")
        return adapter

    one = judged(1)
    assert not one["correction"] and one["gamma_source"] == "файл" and one["gamma_bound"] > 0
    pooled = judged(3)
    assert not pooled["correction"] and pooled["reason"] == pooled_file_text(3) and pooled["gamma_bound"] is None
    assert "файл карточки на 3 шт. не привязан к экземпляру, норма не назначена; не покрыто 1 МГц–6 ГГц" in (
        bench_api._unbounded_text(pooled))
    # a pooled card WITHOUT a file is not told about a file it does not have
    monkeypatch.setattr(bench_api, "_latest_file", lambda _uow, _card_id: None)
    bare = judged(3)
    assert "не привязан к экземпляру" not in bare["reason"] + bench_api._unbounded_text(bare)


# ---- the REAL КБ plan (`vna_plan`) against the bench, mil-55339 simple adapters in the registry -------------------------

def _thru_file(env, card_id, number, start_hz, day):
    """An ideal-thru «Замер ВАЦ» file of the card from `start_hz` to 18 ГГц, measured on `day`."""
    points = grid(dict(start_hz=start_hz, stop_hz=18e9, points=1601))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=card_id, kind="Прочее", file_name=f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, {number}.s2p",
            content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
            uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()


def _real_plan_setup(env, monkeypatch, simple):
    """The registry as `vna_plan` reads it: ACM and cables with f_min, permanent СИ.006/007 (3,5 M–F), СИ.050/051
    (3,5 F–F, valid thru files from 10 МГц, ADP1A norm) and the confirmed SMA m–m `simple` cards — (number, quantity) —
    with the norm MIL-PRF-55339/55 (from 0,5 ГГц). The КБ: SMA розетка on both sides, band 1–3000 МГц. → task id."""
    from dataclasses import replace
    from types import SimpleNamespace

    from app.modules.production.infrastructure import ProductionOperationRow, ProductionTaskRow
    from app.workflows import vna_bench_api as bench_api
    from app.workflows import vna_plan_api
    from app.workflows.coax_vswr_api import CoaxRefs
    from tests.workflows.test_coax_vswr_api import NORM

    with env["sessions"]() as session:
        rf = RfRepository(session)
        for key in ("acm", "cable1", "cable2"):
            current = rf.get(env["ids"][key])
            # the port cables end in 3,5 мм вилка: СИ.006/007 sit on them with their розетка, the plane is their вилка
            ends = (port("N"), port()) if key != "acm" else current.interfaces
            rf.save(env["ids"][key], replace(current, f_min_ghz=0.0, interfaces=ends))
        session.commit()
    precise = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", 0, norm_id="adp1a-35")
    for number in ("СИ.006", "СИ.007"):
        _stand_card(env, number, "Переход ADP1A-35M-35F", precise, parent=UUID(S2_INSTRUMENT))
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", 0, norm_id="adp1a-35")
    for number in ("СИ.050", "СИ.051"):
        _thru_file(env, _stand_card(env, number, "Переход ADP1A-35F-35F", ff), number, 10e6, env["clock"].now)
    sma = RfInterface("SMA", "вилка", "штырь", 50, 18, True, "Паспорт")
    mil = RfDetails((sma, sma), "adapter", True, "Паспорт", 0, norm_id="mil-55339-55")
    cards = {number: _stand_card(env, number, "Переходник SMA–SMA", mil, quantity=quantity) for number, quantity in simple}
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number="VNA-R", source_idempotency_key="vna-r", source_fingerprint="x",
                    version=1, created_at=env["clock"].now, project="Тест", item="КБ", name="Кабель", quantity=1,
                    status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR", stage="Контроль",
                    description="Контроль КСВН", seconds_per_unit=1, setup_seconds=1, norm_seconds=2))
        session.commit()
    norm = {**NORM, "bandMhz": [1, 3000]}
    rows = tuple({"coaxArticle": article, "coaxType": "SMA female", "Волновое сопротивление, Ом": "50", "Частота до, ГГц": "18"}
                 for article in ("SMA-F-1", "SMA-F-2"))
    coax = SimpleNamespace(name="RG-316", name_key="RG316", aliases=(), params={"velocity_pct": 70, "impedance_ohm": 50})
    for module in (vna_plan_api, bench_api):
        monkeypatch.setattr(module, "_task_etk", lambda *args: ({}, {"current_revision": 3}, None))
        monkeypatch.setattr(module, "task_norm", lambda *args: norm)
    monkeypatch.setattr(vna_plan_api, "coax_config", lambda document: {"sideA": {"article": "SMA-F-1"},
                                                                      "sideB": {"article": "SMA-F-2"}})
    monkeypatch.setattr(vna_plan_api, "cable_card", lambda cards_, name: cards_[0])
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (rows, (coax,), ()))
    return task_id, operation_id, cards


def _real_plan(env, task_id, operation_id):
    from app.workflows.vna_plan_api import vna_plan

    return vna_plan(task_id, operation_id, UUID(S2_INSTRUMENT), None, env["clock"].now, app.state.production_uow_factory,
                    None, None)


def _bench_judges(env, card_id, band_hz=(1e6, 3e9)):
    """What the bench itself says of this card standing first after СИ.050/051 (corrected) — `_judge_adapter`."""
    from app.modules.production.infrastructure import SqlAlchemyProductionUnitOfWork
    from app.shared.clock import MOSCOW, as_utc
    from app.workflows import vna_bench_api as bench_api

    with SqlAlchemyProductionUnitOfWork(env["sessions"]) as uow:
        card, rf = bench_api._card(uow, card_id)
        adapter = {}
        points = [band_hz[0] + (band_hz[1] - band_hz[0]) * i / 400 for i in range(401)]
        today = as_utc(env["clock"].now).astimezone(MOSCOW).date()
        bench_api._judge_adapter(uow, adapter, card, rf, today, band_hz, points, None, "S50180")
    return adapter, f"Переход стенда {card.inventory_number}: {bench_api._unbounded_text(adapter)}"


@pytest.mark.parametrize("variant", ["no_file", "pooled_file", "expired_file"])
def test_the_real_plan_refuses_a_mil_55339_adapter_with_the_bench_reason(env, monkeypatch, variant):
    """Review of f3f998c: the REAL `vna_plan` over the registry gives the very reason the bench gives for the same КБ."""
    simple = [("СИ.054", 2)] if variant == "pooled_file" else [("СИ.054", 1), ("СИ.055", 1)]
    task_id, operation_id, cards = _real_plan_setup(env, monkeypatch, simple)
    if variant == "pooled_file":
        _thru_file(env, cards["СИ.054"], "СИ.054", 1e6, env["clock"].now)
    if variant == "expired_file":
        for number, card_id in cards.items():   # from 10 МГц: it would correct (held down to 1 МГц) if it still held
            _thru_file(env, card_id, number, 10e6, env["clock"].now - timedelta(days=400))
    plan = _real_plan(env, task_id, operation_id)
    chains = plan["chains"]
    assert plan["status"] == "blocked" and chains["status"] == "blocked", chains
    adapter, bench_text = _bench_judges(env, cards["СИ.054"])
    assert not adapter["correction"] and chains["band_refusals"][0] == bench_text
    if variant == "no_file":
        assert "файла замера нет, норма MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц" in bench_text
    if variant == "pooled_file":
        assert "файл карточки на 2 шт. не привязан к экземпляру" in bench_text and len(chains["band_refusals"]) == 1
    if variant == "expired_file":
        assert "старше 12 мес." in adapter["reason"] and f"(без поправки: {adapter['reason']})" in bench_text
        assert "не покрыто 1–10 МГц" in bench_text
    refused = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}}, expect=409)["detail"]
    assert refused["code"] == "adapter_uncharacterized" and refused["message"] == "; ".join(chains["band_refusals"])
    assert refused["message"].startswith(bench_text)


def _passed_messages(env):
    from app.modules.production.vswr import VSWR_PASSED_TOPIC
    from app.shared.persistence import OutboxMessageRow

    with env["sessions"]() as session:
        return list(session.scalars(select(OutboxMessageRow).where(OutboxMessageRow.topic == VSWR_PASSED_TOPIC)))


def _measurements(env):
    from app.modules.production.infrastructure import ProductionVswrMeasurementRow

    with env["sessions"]() as session:
        return [(m.attempt, m.verdict, m.verdict_manual, m.verdict_reason, dict(m.file_meta)) for m in session.scalars(
            select(ProductionVswrMeasurementRow).order_by(ProductionVswrMeasurementRow.attempt))]


def _confirm(env, item, reason, client=None, expect=200):
    view = state(env)
    client = client or env["admin"]
    response = client.post(URL + session_path(view, f"/items/{item['id']}/confirm"),
                           json={"version": view["session"]["version"], "reason": reason}, headers=_csrf(client))
    assert response.status_code == expect, response.text
    return response.json()


def _with_loss_norm(monkeypatch):
    """A loss norm (1 дБ) so a good КБ is a full pass: only then `production.vswr_passed` goes to the outbox."""
    from decimal import Decimal

    from app.workflows import vna_bench_api as bench_api
    monkeypatch.setattr(bench_api, "measured_loss_norm", lambda norm: Decimal("1.000"))


def _latest_ready(env, task_id):
    from app.modules.production.vswr import VswrVerdict

    with app.state.production_uow_factory() as uow:
        serial = uow.serials.by_position(task_id, 1)
        latest = uow.vswr.latest_for_serial(serial.id)
        verdicts = uow.vswr.latest_verdicts([serial.id])
        return latest.outcome is VswrVerdict.PASS, verdicts[serial.id]


def test_a_pass_through_an_unconfirmed_adapter_is_held_for_the_controller(env, monkeypatch):
    """СТО ФРАК-002 (#1151): a КБ through a simple adapter without confirmed maker data (plan «Требуется согласование
    метода») — the bench «Годно» is advisory: no `production.vswr_passed` (no auto-acceptance, no passport), the item is
    not ready for acceptance until the ОТК controller confirms it with a reason."""
    from app.modules.production.vswr import VswrVerdict

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    _, _, _, item, _, settings, _ = _measure_adapter_assembly(env, task_id)
    verdict = item["verdict"]
    assert verdict["code"] == "pass" and verdict["final"] and verdict["confirmation_needed"], verdict
    assert "СИ.054" in verdict["confirmation_text"] and "Требуется согласование метода" in verdict["confirmation_text"]
    assert settings["automatic_acceptance"] is False
    [(attempt, stored, manual, _, meta)] = _measurements(env)
    assert stored == "pass" and not manual and "СИ.054" in meta["confirmation_required"]
    assert _passed_messages(env) == []
    assert _latest_ready(env, task_id) == (False, VswrVerdict.HELD)   # neither auto-accept nor a box as good


def test_the_controller_confirms_a_held_pass_only_with_a_reason(env, monkeypatch):
    from app.modules.production.vswr import VswrVerdict

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert _passed_messages(env) == []
    refused = _confirm(env, item, "   ", expect=422)["detail"]
    assert "Укажите причину" in refused["message"] and len(_measurements(env)) == 1
    done = _confirm(env, item, "Переход СИ.054 проверен по паспорту поставщика")
    confirmed = done["session"]["items"][0]["verdict"]
    assert not confirmed["confirmation_needed"] and confirmed["code"] == "pass"
    assert confirmed["confirmed_by"]["reason"].startswith("Подтверждение контролёра: Переход СИ.054 проверен")
    measurements = _measurements(env)
    assert [(a, v, m) for a, v, m, _, _ in measurements] == [(1, "pass", False), (2, "pass", True)]
    assert measurements[1][4]["confirmation_reason"] == "Переход СИ.054 проверен по паспорту поставщика"
    assert _latest_ready(env, task_id) == (True, VswrVerdict.PASS)
    with env["sessions"]() as session:
        events = list(session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vswr_pass_confirmed")))
    assert len(events) == 1 and events[0].details["reason"] == "Переход СИ.054 проверен по паспорту поставщика"
    # Only now the outbox carries the pass (auto-acceptance and the passport print of #1095), for the confirmed attempt.
    [message] = _passed_messages(env)
    with app.state.production_uow_factory() as uow:
        latest = uow.vswr.latest_for_serial(uow.serials.by_position(task_id, 1).id)
    assert message.payload["measurement_id"] == str(latest.id) and latest.verdict_manual
    assert _confirm(env, item, "ещё раз", expect=409)["detail"]["code"] == "stale"


@pytest.mark.parametrize("permissions", [{"quality": "view"}, {"production": "edit"}, {}])
def test_only_an_otk_controller_confirms_a_held_pass(env, monkeypatch, permissions):
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    view = state(env)
    monkeypatch.setitem(app.dependency_overrides, authenticated_principal, lambda: Principal(
        actor=Actor(id=uuid4(), name="Наладчик", department="Цех"), email="fitter@example.test",
        roles=frozenset(), permissions=permissions))
    response = env["admin"].post(URL + session_path(view, f"/items/{item['id']}/confirm"),
                                 json={"version": view["session"]["version"], "reason": "годен"},
                                 headers=_csrf(env["admin"]))
    assert response.status_code == 403, response.text
    assert len(_measurements(env)) == 1 and _passed_messages(env) == []


def test_a_fail_through_an_unconfirmed_adapter_flows_as_before(env, monkeypatch):
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 4.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "fail" and not item["verdict"]["confirmation_needed"], item["verdict"]
    assert [(v, m) for _, v, m, _, _ in _measurements(env)] == [("fail", False)]
    assert _confirm(env, item, "годен", expect=409)["detail"]["code"] == "not_final"


def test_a_pass_within_norm_plus_u_through_an_unconfirmed_adapter_is_held(env, monkeypatch):
    """2,0 at the 2,0 norm (was «на границе» before 04.12.2026): годно by one measurement — through an unconfirmed
    adapter that pass waits for the controller's confirmation, as every pass does."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    env["stub"].dut_vswr = 2.0
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["confirmation_needed"], item["verdict"]
    assert [(v, m) for _, v, m, _, _ in _measurements(env)] == [("pass", False)]


def test_a_pass_through_confirmed_adapters_is_not_held(env, monkeypatch):
    task_id, *_ = _adapter_assembly(env, monkeypatch)
    _with_loss_norm(monkeypatch)
    item = _measure_adapter_assembly(env, task_id)[3]
    assert item["verdict"]["code"] == "pass" and not item["verdict"]["confirmation_needed"]
    assert item["verdict"]["confirmation_text"] is None
    [(_, _, _, _, meta)] = _measurements(env)
    assert "confirmation_required" not in meta and _latest_ready(env, task_id)[0]
    assert len(_passed_messages(env)) == 1


def test_an_adhoc_sma_assembly_needs_35_ff_first_and_never_offers_sma_ff(env, monkeypatch):
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-female"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    mm = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    sma_ff = RfDetails((RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт"),) * 2, "adapter", True, "Паспорт")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.051", "3,5 мм F-F", ff, thru_file=True)
    junk = _stand_card(env, "СИ.099", "SMA f-f", sma_ff, thru_file=True)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    refused = post(env, session_path(view, "/plan"), {"target": target})["refusal"]
    # СИ.050/009 are there, but a female item behind them needs a male-male SMA adapter — none is registered
    assert refused["code"] == "no_adapter" and "простого SMA-перехода" in refused["message"], refused
    mm1 = _stand_card(env, "СИ.040", "SMA m-m", mm, thru_file=True)
    mm2 = _stand_card(env, "СИ.041", "SMA m-m", mm, thru_file=True)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    assert [(a["end"], a["number"]) for a in plan["adapters"]] == [
        ("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]
    offered = {c["instrument_id"] for side in plan["adapter_choices"].values() for c in side}
    assert str(junk) not in offered and {str(mm1), str(mm2)} <= offered
    # Review: one explicit choice per port applies to the stage offering it (here the SMA stage), the 3,5 F–F stays automatic.
    chosen = post(env, session_path(view, "/plan"), {"target": {**target, "port1": str(mm2)}})
    assert chosen["refusal"] is None, chosen
    assert [(a["end"], a["number"]) for a in chosen["adapters"] if a["end"] == "A"] == [("A", "СИ.050"), ("A", "СИ.041")]
    measure(env, view, target)
    env["stub"].drive()
    assert state(env)["session"]["items"][-1]["verdict"]["code"] == "pass"


def test_an_adhoc_sma_male_assembly_never_mates_the_35_ff_directly(env, monkeypatch):
    """Owner 03.12.2026: SMA never sits on a precision 3,5 мм end — a male SMA item behind СИ.008/009 still needs a
    simple SMA m–f adapter (the wear lands on the cheap adapter)."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-male"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    _port_adapters(env)
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    # m–f adapter (3,5 мм faces as in the sibling test; the bench keys 3,5 мм and SMA as one series)
    mf = RfDetails((port(), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.051", "3,5 мм F-F", ff, thru_file=True)
    _stand_card(env, "СИ.040", "SMA m-f", mf, thru_file=True)
    _stand_card(env, "СИ.041", "SMA m-f", mf, thru_file=True)
    view = calibrate(env)
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    assert [(a["end"], a["number"]) for a in plan["adapters"]] == [
        ("A", "СИ.050"), ("A", "СИ.040"), ("B", "СИ.051"), ("B", "СИ.041")]


def test_sma_ff_is_never_a_fixture_for_the_kit_characterization(env):
    sma_ff = RfDetails((RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт"),) * 2, "adapter", True, "Паспорт")
    ff35 = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт")
    bad = _stand_card(env, "СИ.098", "SMA f-f", sma_ff)
    good = _stand_card(env, "СИ.097", "3,5 мм F-F", ff35)
    from types import SimpleNamespace

    from app.workflows.vna_bench_api import _fixture_choices
    with env["sessions"]() as session:
        shown = {c["instrument_id"] for c in _fixture_choices(SimpleNamespace(session=session))}
    assert str(good) in shown and str(bad) not in shown


def test_a_long_kb_is_swept_on_its_own_band_with_time_outs_scaled_by_its_points(env, monkeypatch):
    """СТО ред. 3, прил. А.2 (Р-4, owner 03.12.2026): a КБ whose А.2 step needs 9000 points on its ETK band gets a
    9000-point session of its own (more than the full grid's 4001); the lost-answer fence and the agent's limit scale
    by 9000 / 4001 — a long sweep is not reported as a lost answer."""
    from app.modules.production.vna_profiles import derive_profile
    from app.modules.production.vna_session_infrastructure import agent_limit_s, command_timeout

    task_id, _, _, _, plan_data = _adapter_assembly(env, monkeypatch)
    norm = plan_data["profile"]["norm"]

    def kb(top_mhz):   # 10,492 м, k 0,7: Δf ≈ 1 МГц → 9000 points on 1…9000 МГц
        return derive_profile({**norm, "bandMhz": [1, top_mhz]}, length_m=10.492, velocity_factor=.7,
                              max_points=200001, instrument_band_ghz=(.0001, 18))

    plan_data["profile"] = kb(9000)
    view = post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    profile = view["session"]["profile"]
    assert (profile["kind"], profile["start_mhz"], profile["stop_mhz"], profile["points"]) == ("assembly", 1.0, 9000.0, 9000)
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow).where(VnaSessionRow.state.not_in(("aborted", "recorded", "failed"))))
        assert agent_limit_s(row) == 270 and command_timeout(row) == timedelta(seconds=180 * 9000 / 4001)


def test_adhoc_choices_unify_series_case(env, monkeypatch):
    """«FAKRA» и «Fakra» в БД.КОАКС — одна серия в списке выбора; одиночные серии не меняются."""
    from app.workflows import vna_bench_api as bench_api

    rows = [{"coaxArticle": "F-1", "coaxType": "FAKRA"}, {"coaxArticle": "F-2", "coaxType": "Fakra"},
            {"coaxArticle": "F-3", "coaxType": "FAKRA"}, {"coaxArticle": "S-1", "coaxType": "Sma"},
            {"coaxArticle": "S-2", "coaxType": "SMA"}, {"coaxArticle": "M-1", "coaxType": "Mini"}]
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    body = env["admin"].get(URL + "/adhoc/choices").json()
    assert {c["article"]: c["series"] for c in body["connectors"]} == {
        "F-1": "FAKRA", "F-2": "FAKRA", "F-3": "FAKRA", "S-1": "SMA", "S-2": "SMA", "M-1": "Mini"}


def test_canonical_series_prefers_most_common_then_uppercase():
    from app.workflows.series_names import canonical_series

    assert canonical_series(["Fakra", "Fakra", "FAKRA"]) == {"Fakra": "Fakra", "FAKRA": "Fakra"}
    assert canonical_series(["Sma", "SMA"]) == {"Sma": "SMA", "SMA": "SMA"}


def test_a_held_pass_in_a_session_calibrated_on_the_si_grid_is_held_too(env, monkeypatch):
    """Review #1161: a КБ measured in a session opened without a КБ (СИ grid «ОТК — переход») through an unconfirmed
    adapter is held the same way — no outbox, not ready."""
    from app.modules.production.vswr import VswrVerdict
    from app.workflows import vna_bench_api as bench_api

    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    planned = bench_api.vna_plan

    def coarse(*args):   # a short КБ: А.2 allows 20 МГц, the grid steps 9,0 МГц
        data = planned(*args)
        return {**data, "profile": {**data["profile"], "target_step_mhz": 20.0}}
    monkeypatch.setattr(bench_api, "vna_plan", coarse)
    env["stub"].dut_vswr = 1.0
    view = _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["confirmation_needed"], item["verdict"]
    assert "СИ.054" in item["verdict"]["confirmation_text"]
    assert _passed_messages(env) == [] and _latest_ready(env, task_id) == (False, VswrVerdict.HELD)


def test_an_admin_confirms_a_held_pass_on_someone_elses_session(env, monkeypatch):
    """Review #1161: the administrator may confirm too (journaled under his name), like he may stop the session."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    item = _measure_adapter_assembly(env, task_id)[3]
    with env["sessions"]() as session:
        session.scalar(select(VnaSessionRow)).operator_id = uuid4()   # the opener is someone else
        session.commit()
    done = _confirm(env, item, "Переход проверен по паспорту поставщика")
    assert not done["session"]["items"][0]["verdict"]["confirmation_needed"]
    assert len(_passed_messages(env)) == 1 and _latest_ready(env, task_id)[0]


def test_a_re_measure_of_a_held_bench_pass_is_held_again_and_the_old_confirmation_is_refused(env, monkeypatch):
    """A re-measure after a held pass is a new record (held again — the same adapters); confirming the item the
    controller saw before the re-measure is refused as changed (`expected_id`), the new one is confirmed."""
    task_id, *_ = _unconfirmed_sma_assembly(env, monkeypatch, "escc-3402-003-sma", vswr_max=2.0)
    _with_loss_norm(monkeypatch)
    env["stub"].dut_vswr = 1.0
    first = _measure_adapter_assembly(env, task_id)[3]
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    env["stub"].dut_vswr = 1.05
    measure(env, state(env), target)
    env["stub"].drive()
    second = state(env)["session"]["items"][-1]
    assert second["id"] != first["id"] and second["verdict"]["confirmation_needed"], second["verdict"]
    assert [(a, v, m) for a, v, m, _, _ in _measurements(env)] == [(1, "pass", False), (2, "pass", False)]
    stale = _confirm(env, first, "Переход проверен", expect=422)["detail"]
    assert "Замер изделия изменился" in stale["message"] and _passed_messages(env) == []
    _confirm(env, second, "Переход проверен")
    assert len(_passed_messages(env)) == 1


def _unconfirmed_adhoc(env, monkeypatch, dut_vswr=1.2):
    """«Своя сборка» through СИ.031 SMA m–m whose maker data are unconfirmed (no f_max) but has a good file (ideal
    thru, measured yesterday) — planned and corrected, the «Годно» held for the controller."""
    from app.workflows import vna_bench_api as bench_api

    rows = ({**ADHOC_ROWS[0], "Тип/Серия": "SMA-female"}, {**ADHOC_ROWS[1], "Тип/Серия": "SMA-male"})
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    adapter = uuid4()
    loose = RfInterface("SMA", "вилка", "штырь", 50, None, False, "")
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=adapter, version=1, inventory_number="СИ.031", name="Переходник SMA male–SMA male",
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", serial_number=""))
        session.flush()
        RfRepository(session).save(adapter, RfDetails((loose, loose), "adapter", False, norm_id="escc-3402-003-sma"))
        session.commit()
    view = calibrate(env)
    points = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=adapter, kind="Прочее",
                    file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now.date() - timedelta(days=1):%d.%m.%Y}, СИ.031.s2p",
                    content=touchstone(points, [0j] * len(points), [1 + 0j] * len(points)), uploaded_at=env["clock"].now,
                    uploaded_by=session.scalar(select(VnaSessionRow.operator_id))))
        session.commit()
    target = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["refusal"] is None, plan
    env["stub"].dut_vswr = dut_vswr
    measure(env, state(env), target)
    env["stub"].drive()
    return state(env)["session"]["items"][-1]


def _adhoc_passport(env, item):
    return env["admin"].get(URL + session_path(state(env), f"/items/{item['id']}/passport"))


def test_an_adhoc_pass_through_an_unconfirmed_adapter_gets_no_passport_until_the_controller_confirms(env, monkeypatch):
    """Review #1161: «Своя сборка» too — the «Годно» is held, the passport is refused (409) with the reason, the
    controller confirms with a reason (journaled); then the passport carries his confirmation."""
    item = _unconfirmed_adhoc(env, monkeypatch)
    verdict = item["verdict"]
    assert verdict["code"] == "pass" and verdict["final"] and verdict["confirmation_needed"], verdict
    assert "СИ.031" in verdict["confirmation_text"]
    refused = _adhoc_passport(env, item)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_final"
    assert refused.json()["detail"]["message"].startswith("Паспорт — после подтверждения контролёра: замер через переход СИ.031")
    assert _confirm(env, item, "  ", expect=422)["detail"]["message"].startswith("Укажите причину")
    done = _confirm(env, item, "Переход СИ.031 сверен с паспортом")["session"]["items"][-1]["verdict"]
    assert not done["confirmation_needed"] and done["confirmed_by"]["reason"].startswith(
        "Подтверждение контролёра: Переход СИ.031 сверен с паспортом")
    with env["sessions"]() as session:
        [event] = session.scalars(select(AuditEventRow).where(
            AuditEventRow.event_type == "production.vswr_pass_confirmed")).all()
        stored = session.scalar(select(VnaBenchItemRow).where(VnaBenchItemRow.kind == "adhoc"))
        assert stored.result["confirmation"]["reason"].startswith("Подтверждение контролёра:")
    assert event.details["reason"] == "Переход СИ.031 сверен с паспортом"
    passport = _adhoc_passport(env, item)
    assert passport.status_code == 200, passport.text
    assert passport.json()["verdict"] == "pass"
    assert passport.json()["checks"][0]["measurement"]["verdict_reason"].startswith("Подтверждение контролёра: Переход СИ.031")
    assert _confirm(env, item, "ещё раз", expect=409)["detail"]["code"] == "stale"



def test_an_adhoc_fail_through_an_unconfirmed_adapter_is_never_held(env, monkeypatch):
    """Only a pass waits for the controller; a fail is final as before and there is nothing to confirm."""
    item = _unconfirmed_adhoc(env, monkeypatch, dut_vswr=3.0)
    assert item["verdict"]["code"] == "fail" and item["verdict"]["final"] and not item["verdict"]["confirmation_needed"]
    assert _confirm(env, item, "годен", expect=409)["detail"]["code"] == "not_final"
    assert _adhoc_passport(env, item).status_code == 200
