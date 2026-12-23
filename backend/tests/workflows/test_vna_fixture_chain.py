"""«Оснастка» of a СИ on the VNA bench: a chain of up to three fixtures per side (owner 03.12.2026, T5)."""

import cmath
from datetime import timedelta
import hashlib
import json
import math
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.vna_deembed import swapped
from app.modules.production.vna_dsp import TRACES, TwoPort, cascade, read_touchstone
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.modules.production import vna_bench as bench
from tests.identity.test_api_tokens import tokens_api  # noqa: F401
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows.test_vna_bench_api import (calibrate, env, grid, measure, port, post, session_path,  # noqa: F401
                                                state, touchstone)


def network(points, seed: float) -> TwoPort:
    """A small, frequency-dependent, non-symmetric adapter (|Γ| ≈ 0,01, ~0,04 дБ): turning it changes the numbers."""
    s11 = [0.010 * cmath.exp(1j * (seed + 2 * math.pi * f * 3e-11)) for f in points]
    s22 = [0.006 * cmath.exp(1j * (2 * seed - 2 * math.pi * f * 2e-11)) for f in points]
    s21 = [0.995 * cmath.exp(-1j * 2 * math.pi * f * (20e-12 + seed * 1e-12)) for f in points]
    s12 = [v * (1 - 1e-4 * seed) for v in s21]
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=s21, S12=s12, S22=s22))


def dut_network(points) -> TwoPort:
    s11 = [complex(0.0099, 0.0005) * cmath.exp(1j * 2 * math.pi * f * 1e-11) for f in points]
    s21 = [0.99 * cmath.exp(-1j * 2 * math.pi * f * 45e-12) for f in points]
    return TwoPort.from_traces(list(points), dict(S11=s11, S21=s21, S12=s21, S22=[v * 0.9 for v in s11]))


def content_of(data: TwoPort) -> bytes:
    return touchstone(list(data.frequencies), list(data.s11), list(data.s21), list(data.s12), list(data.s22))


def oriented(data: TwoPort, reversed_: bool) -> TwoPort:
    return bench.reversed_two_port(data) if reversed_ else data


def embed(env, left: list, right: list):
    """The stub sweeps the item behind these chains (each (data, reversed), from the VNA port toward the item):
    T = T_l0·T_l1·T_dut·T_r1·T_r0."""
    def sweep(profile):
        points = grid(profile)
        chain = [oriented(d, r) for d, r in left] + [dut_network(points)] + [oriented(d, r) for d, r in reversed(right)]
        return content_of(cascade(chain))
    env["stub"].sweep = sweep


def card(env, number, faces, *, data: TwoPort | None = None, name="Переход коаксиальный", parent=None, day=None):
    norm_id = "escc-3402-003-sma" if all(face.series == "SMA" for face in faces) else "adp1a-35"
    """A registry adapter with its RF faces and, when `data` is given, its own «Замер ВАЦ» file of `day`."""
    card_id = uuid4()
    day = day or env["clock"].now
    with env["sessions"]() as session:
        session.add(ProductionInstrumentRow(id=card_id, version=1, inventory_number=number, name=name,
                    instrument_type="Оснастка", kind="Принадлежность", status="Действует", parent_id=parent,
                    serial_number=f"S-{number}"))
        session.flush()
        RfRepository(session).save(card_id, RfDetails(tuple(faces), "adapter", True, "Паспорт", norm_id=norm_id))
        if data is not None:
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=card_id, kind="Прочее",
                file_name=f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, {number}.s2p", content=content_of(data),
                uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    return card_id


def profile_points(env):
    with env["sessions"]() as session:
        return grid(session.scalar(select(VnaSessionRow)).snapshot["profile"])


def mating_totals(env, numbers: dict) -> dict:
    """{(number, end): matings} of the named cards."""
    by_id = {v: k for k, v in numbers.items()}
    with env["sessions"]() as session:
        rows = session.execute(select(InstrumentMatingRow.instrument_id, InstrumentMatingRow.side,
                                      func.sum(InstrumentMatingRow.delta)).where(
            InstrumentMatingRow.instrument_id.in_(list(by_id))).group_by(
            InstrumentMatingRow.instrument_id, InstrumentMatingRow.side)).all()
    return {(by_id[i], side): int(total) for i, side, total in rows}


def recorded_file(env, item_id):
    view = state(env)
    post(env, session_path(view, f"/items/{item_id}/record"), {"version": view["session"]["version"]})
    with env["sessions"]() as session:
        row = session.scalar(select(ProductionInstrumentFileRow).where(
            ProductionInstrumentFileRow.instrument_id == env["ids"]["dut"]))
        return row.file_name, bytes(row.content)


def _ids(text: str) -> str:
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<id>", text)


# ---- (i) one fixture per side, the old single-object form ------------------------------------------------------------
# Captured on base 0915c363c before the chain (T5): the plan, the recorded file and the matings must not move.
BASE_PLAN_SHA = "bbdea61a9809d34f8b81a21ce6392cf08a535007b1bb66f2664d6b94ec2180d0"
BASE_DATA_SHA = "2243a93f26f891a64238019c868dec5892a59f7f2f8f140eedd2345634aa4a2d"   # numbers rounded to 9 digits
BASE_PORTS_DATA_SHA = BASE_DATA_SHA   # the same DUT behind the same fixtures, turned the other way


def _rounded(line: str) -> str:
    """Numbers to 9 significant digits: libm differs between Windows and Linux in the last bits (CI runs on Linux)."""
    def one(token: str) -> str:
        try:
            return f"{float(token):.9g}"
        except ValueError:
            return token
    return " ".join(one(token) for token in line.split())


def data_sha(content: bytes) -> str:
    return hashlib.sha256("\n".join(_rounded(line) for line in content.decode().splitlines()
                                    if not line.startswith("!")).encode()).hexdigest()


def comments(content: bytes) -> list[str]:
    return [_ids(line) for line in content.decode().splitlines() if line.startswith("!")]


@pytest.mark.parametrize("as_list", [False, True])
def test_one_fixture_per_side_keeps_the_plan_the_file_and_the_matings(env, as_list):
    """No port adapters (the plane is the cable end, 3,5 мм розетка): СИ.060 (3,5 M–F) on the left as listed, СИ.061
    (3,5 M–M) turned on the right. The old object and a one-element list give base's plan, file and matings."""
    view = calibrate(env)
    points = profile_points(env)
    left = card(env, "СИ.060", (port(), port(male=False)), data=network(points, 1.0))
    right = card(env, "СИ.061", (port(), port()), data=network(points, 2.0))
    sides = dict(left=dict(instrument_id=str(left)), right=dict(instrument_id=str(right), reversed=True))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]),
                  **({k: [v] for k, v in sides.items()} if as_list else sides))
    embed(env, [(network(points, 1.0), False)], [(network(points, 2.0), True)])
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["connection_hint"] == ("Цепочка «слева СИ.060, справа СИ.061 (обратно)»: сторона 1 — к порту 1 ВАЦ, "
                                       "сторона 2 — к порту 2")
    # 22.12.2026: added to the answer; everything else is byte for byte the base's.
    assert plan.pop("chain_token") and plan.pop("stand")["can_build"] is True
    assert [(one["end"], one["number"], one["reversed"], one["side_to_port"], one["turnable"]) for one in plan.pop("adapters")] == [
        ("A", "СИ.060", False, 1, False), ("B", "СИ.061", True, 1, True)]
    assert hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest() == BASE_PLAN_SHA
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass" and item["verdict"]["instrument_check"]["status"] == "ok"
    numbers = {"СИ.035": env["ids"]["dut"], "СИ.060": left, "СИ.061": right, "СИ.100": env["ids"]["cable1"],
               "СИ.101": env["ids"]["cable2"]}
    assert mating_totals(env, numbers) == {("СИ.035", "A"): 1, ("СИ.035", "B"): 1, ("СИ.060", "A"): 1,
                                           ("СИ.060", "B"): 1, ("СИ.061", "A"): 1, ("СИ.061", "B"): 1,
                                           ("СИ.100", "B"): 2, ("СИ.101", "B"): 2}   # cables: the АКМ + the chain
    _, content = recorded_file(env, item["id"])
    assert data_sha(content) == BASE_DATA_SHA
    lines = comments(content)
    assert lines[3] == "! Chain: слева СИ.060, справа СИ.061 (обратно); stored port 1 faces VNA port 1"
    assert [line.split(";")[0] for line in lines if line.startswith("! Fixture")] == [
        "! Fixture СИ.060: file=Замер ВАЦ S50180, АКМ, 05.10.2026, СИ.060.s2p",
        "! Fixture СИ.061: file=Замер ВАЦ S50180, АКМ, 05.10.2026, СИ.061.s2p"]


def test_one_fixture_per_side_with_port_adapters_keeps_the_file_and_the_matings(env):
    """With СИ.006/007 the hint names the ports (T5); the file and the matings stay base's."""
    from tests.workflows.test_vna_bench_api_more import _port_adapters
    one, two = _port_adapters(env)
    view = calibrate(env)
    points = profile_points(env)
    left = card(env, "СИ.060", (port(male=False), port(male=False)), data=network(points, 1.0))
    right = card(env, "СИ.061", (port(), port(male=False)), data=network(points, 2.0))
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]),
                  left=dict(instrument_id=str(left), reversed=True), right=dict(instrument_id=str(right)))
    embed(env, [(network(points, 1.0), True)], [(network(points, 2.0), False)])
    plan = post(env, session_path(view, "/plan"), {"target": target})
    assert plan["connection_hint"] == ("порт 1 (СИ.006) → СИ.060 (обратно) → сторона 1 изделия; "
                                       "сторона 2 → СИ.061 → порт 2 (СИ.007)")
    measure(env, view, target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    numbers = {"СИ.035": env["ids"]["dut"], "СИ.060": left, "СИ.061": right, "СИ.006": one, "СИ.007": two}
    assert mating_totals(env, numbers) == {("СИ.035", "A"): 1, ("СИ.035", "B"): 1, ("СИ.060", "A"): 1,
                                           ("СИ.060", "B"): 1, ("СИ.061", "A"): 1, ("СИ.061", "B"): 1,
                                           ("СИ.006", "A"): 2, ("СИ.007", "A"): 2}
    _, content = recorded_file(env, item["id"])
    assert data_sha(content) == BASE_PORTS_DATA_SHA
    assert comments(content)[3] == "! Chain: слева СИ.060 (обратно), справа СИ.061; stored port 1 faces VNA port 1"


# ---- two fixtures per side ---------------------------------------------------------------------------------------------

def chain_bench(env):
    """СИ.006/007 on the ports (3,5 вилка outside); left: СИ.008 (3,5 F–F) → СИ.041 (SMA, listed розетка–вилка, turned);
    right from port 2: СИ.019 (3,5 F–F) → СИ.042 (SMA M–M); the item СИ.035 (3,5 вилка А – розетка Б)."""
    from tests.workflows.test_vna_bench_api_more import _port_adapters
    one, two = _port_adapters(env)
    view = calibrate(env)
    points = profile_points(env)
    nets = {n: network(points, seed) for n, seed in (("СИ.008", 1.0), ("СИ.041", 2.0), ("СИ.019", 3.0), ("СИ.042", 4.0))}
    faces = {"СИ.008": (port(male=False), port(male=False)), "СИ.041": (port("SMA", False), port("SMA")),
             "СИ.019": (port(male=False), port(male=False)), "СИ.042": (port("SMA"), port("SMA"))}
    ids = {n: card(env, n, faces[n], data=nets[n]) for n in nets}
    ids.update({"СИ.006": one, "СИ.007": two, "СИ.035": env["ids"]["dut"]})
    target = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]),
                  left=[dict(instrument_id=str(ids["СИ.008"])), dict(instrument_id=str(ids["СИ.041"]), reversed=True)],
                  right=[dict(instrument_id=str(ids["СИ.019"])), dict(instrument_id=str(ids["СИ.042"]))])
    embed(env, [(nets["СИ.008"], False), (nets["СИ.041"], True)], [(nets["СИ.019"], False), (nets["СИ.042"], False)])
    return SimpleNamespace(view=view, points=points, nets=nets, ids=ids, target=target)


def test_two_fixtures_per_side_are_removed_in_their_order_and_s2vna_gets_the_same_cascade(env):
    bench_ = chain_bench(env)
    plan = post(env, session_path(bench_.view, "/plan"), {"target": bench_.target})
    assert plan["refusal"] is None, plan
    assert plan["connection_hint"] == ("порт 1 (СИ.006) → СИ.008 → СИ.041 (обратно) → сторона 1 изделия; "
                                       "сторона 2 → СИ.042 → СИ.019 → порт 2 (СИ.007)")
    measure(env, bench_.view, bench_.target)
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    assert item["verdict"]["code"] == "pass", item["verdict"]
    assert item["verdict"]["instrument_check"]["status"] == "ok", item["verdict"]["instrument_check"]

    # (iii) the run keeps each fixture's order; the adapters S2VNA removes follow it
    from app.workflows.vna_bench_api import _item_adapters
    with env["sessions"]() as session:
        steps = session.scalar(select(VnaSessionRow.steps))
    meta = next(s["item"] for s in steps if (s.get("item") or {}).get("kind") == "instrument")
    numbers = {str(v): k for k, v in bench_.ids.items()}
    assert [(f["side"], f["order"], f["inventory_number"], f["reversed"]) for f in meta["fixtures"]] == [
        ("left", 0, "СИ.008", False), ("left", 1, "СИ.041", True), ("right", 0, "СИ.019", False),
        ("right", 1, "СИ.042", False)]
    assert meta["chain"] == "слева СИ.008 → СИ.041 (обратно); справа СИ.042 → СИ.019"
    assert [(a["side"], a["order"], numbers[a["instrument_id"]]) for a in _item_adapters(None, meta)] == [
        ("left", 0, "СИ.008"), ("left", 1, "СИ.041"), ("right", 0, "СИ.019"), ("right", 1, "СИ.042")]
    spec = next(s["args"]["deembed"] for s in reversed(steps)
                if s["op"] == "apply_screen" and (s["args"].get("deembed") or {}).get("ports"))
    assert [[numbers[a["instrument_id"]] for a in p["adapters"]] for p in spec["ports"]] == [
        ["СИ.008", "СИ.041"], ["СИ.019", "СИ.042"]]
    nets = bench_.nets
    expected = {1: cascade([nets["СИ.008"], oriented(nets["СИ.041"], True)]),
                2: swapped(cascade([nets["СИ.042"], nets["СИ.019"]]))}
    for spec_port in spec["ports"]:
        got = env["stub"].network(dict(session_id=bench_.view["session"]["id"]), spec_port["sha256"])
        want = expected[spec_port["port"]]
        assert got.frequencies == want.frequencies
        assert max(abs(a - b) for t in TRACES for a, b in zip(got.trace(t), want.trace(t))) < 1e-12

    # (ii) the recorded item is the synthetic DUT behind the 2+2 chain
    _, content = recorded_file(env, item["id"])
    data, dut = read_touchstone(content, "item.s2p"), dut_network(bench_.points)
    assert data.frequencies == dut.frequencies
    assert max(abs(a - b) for t in TRACES for a, b in zip(data.trace(t), dut.trace(t))) < 1e-9
    lines = comments(content)
    assert lines[3] == "! Chain: слева СИ.008 → СИ.041 (обратно); справа СИ.042 → СИ.019; stored port 1 faces VNA port 1"
    assert [line.split("; file=")[0] for line in lines if line.startswith("! Fixture")] == [
        "! Fixture СИ.008: order=0", "! Fixture СИ.041: order=1", "! Fixture СИ.019: order=0",
        "! Fixture СИ.042: order=1"]

    # (v) matings of the first connection, by hand: the item both ends; per side the item-facing end of the last
    # fixture, the plane (СИ.006/007 outer end, +1 from the АКМ) with fixture 0's port end, fixture 1's port end with
    # fixture 0's item end. СИ.041 turned on the left: А faces the item. Right, as measured: А faces the item.
    assert mating_totals(env, bench_.ids) == {
        ("СИ.035", "A"): 1, ("СИ.035", "B"): 1, ("СИ.006", "A"): 2, ("СИ.007", "A"): 2,
        ("СИ.008", "A"): 1, ("СИ.008", "B"): 1, ("СИ.041", "A"): 1, ("СИ.041", "B"): 1,
        ("СИ.019", "A"): 1, ("СИ.019", "B"): 1, ("СИ.042", "A"): 1, ("СИ.042", "B"): 1}

    # СТО 15.3: the fixture's file holds RECHECK_MATINGS matings after its measurement — then measure it again
    from app.modules.production import adapter_files   # the bench's file check (shared with the VNA plan, #1157)
    original = adapter_files.RECHECK_MATINGS
    try:
        adapter_files.RECHECK_MATINGS = 1
        refused = post(env, session_path(state(env), "/plan"), {"target": bench_.target})["refusal"]
    finally:
        adapter_files.RECHECK_MATINGS = original
    assert refused["code"] == "adapter_uncharacterized"
    assert refused["message"].startswith("Сначала померьте переход СИ.008 заново: после замера перехода СИ.008"), refused
    assert "1 сочленений, контроль — каждые 1 (СТО 15.3)" in refused["message"]


def test_matings_of_a_two_plus_two_chain_at_the_first_and_a_later_connection():
    from app.workflows.vna_bench_api import _instrument_matings
    row = SimpleNamespace(snapshot=dict(cables=[
        dict(instrument_id="c1", end="B", port_adapter=dict(instrument_id="p1", inventory_number="СИ.006", end="A")),
        dict(instrument_id="c2", end="B", port_adapter=dict(instrument_id="p2", inventory_number="СИ.007", end="A"))]))
    fixtures = [dict(side="left", order=0, instrument_id="l0", reversed=False),
                dict(side="left", order=1, instrument_id="l1", reversed=True),
                dict(side="right", order=1, instrument_id="r1", reversed=True),
                dict(side="right", order=0, instrument_id="r0", reversed=False)]

    def counted(connection_no):
        entries = _instrument_matings(row, dict(instrument_id="dut", fixtures=fixtures, connection_no=connection_no))
        assert all(e["delta"] == 1 and e["kind"] == "measurement" for e in entries)
        return sorted((e["instrument_id"], e["end"]) for e in entries)
    # left: l0 as measured (B to the item), l1 turned (A to the item); right: r0 as measured (A to the item), r1 turned
    assert counted(2) == sorted([("dut", "A"), ("dut", "B"), ("l1", "A"), ("r1", "B")])
    assert counted(1) == sorted([("dut", "A"), ("dut", "B"),
                                 ("l1", "A"), ("p1", "A"), ("l0", "A"), ("l1", "B"), ("l0", "B"),
                                 ("r1", "B"), ("p2", "A"), ("r0", "B"), ("r1", "A"), ("r0", "A")])
    # one fixture per side: the pre-chain count (item-facing every time, plane + port-facing with the first)
    single = [dict(side="left", instrument_id="l0", reversed=False)]   # an old run: no `order`
    entries = _instrument_matings(row, dict(instrument_id="dut", fixtures=single, connection_no=1))
    assert [(e["instrument_id"], e["end"]) for e in entries] == [("dut", "A"), ("dut", "B"), ("l0", "B"), ("p1", "A"),
                                                                 ("l0", "A"), ("p2", "A")]


def test_item_adapters_keep_the_fixture_order_and_an_old_run_reads_as_order_0():
    from app.workflows.vna_bench_api import _item_adapters
    base = dict(file_id="f", sha256="s", reversed=False)
    meta = dict(kind="instrument", fixtures=[dict(base, side="right", order=1, instrument_id="r1"),
                                             dict(base, side="left", order=1, instrument_id="l1"),
                                             dict(base, side="left", order=0, instrument_id="l0")])
    assert [(a["side"], a["order"], a["instrument_id"]) for a in _item_adapters(None, meta)] == [
        ("left", 0, "l0"), ("left", 1, "l1"), ("right", 1, "r1")]
    old = dict(kind="instrument", fixtures=[dict(base, side="left", instrument_id="l0")])
    assert [a["order"] for a in _item_adapters(None, old)] == [0]


# ---- (iv) refusals -------------------------------------------------------------------------------------------------------

def test_a_chain_is_refused_in_words(env):
    bench_ = chain_bench(env)
    ids, points = bench_.ids, bench_.points

    def plan(**change):
        target = {**bench_.target, **change}
        return post(env, session_path(bench_.view, "/plan"), {"target": target})["refusal"] or {}

    def one(number, reversed_=False):
        return dict(instrument_id=str(ids[number]), reversed=reversed_)
    left = bench_.target["left"]
    # СИ.006/007 sit inside the calibration
    refused = plan(instrument_id=str(ids["СИ.006"]), left=None, right=None)
    assert refused["message"].startswith("СИ.006 стоит на порту постоянно и входит в калибровку — в этом сеансе"), refused
    assert "оснасткой его не указывают" in plan(right=[one("СИ.007"), one("СИ.042")])["message"]
    # SMA female–female is never used
    ids["СИ.043"] = card(env, "СИ.043", (port("SMA", False), port("SMA", False)), data=network(points, 5.0))
    assert "SMA розетка – розетка на стенде не применяют" in plan(left=[*left, one("СИ.043")])["message"]
    # one instance once — across both sides, and never the item
    assert "СИ.008 указана дважды" in plan(right=[one("СИ.008")])["message"]
    assert plan(left=[one("СИ.035")])["message"] == "Изделие и оснастка должны быть разными экземплярами"
    # neighbouring faces: СИ.041 as listed puts its розетка onto СИ.008's розетка
    assert plan(left=[one("СИ.008"), one("СИ.041")])["message"] == (
        "СИ.041 не стыкуется с СИ.008 — проверьте порядок или «сторона 2 к ВАЦ»")
    assert plan(left=[one("СИ.041", True), one("СИ.008")])["message"].startswith("СИ.041 не стыкуется с СИ.006")
    assert plan(right=[one("СИ.019")])["message"].startswith("СИ.019 не стыкуется с СИ.035")
    # a fixture without its own file, a file short of the band, an expired file
    ids["СИ.044"] = card(env, "СИ.044", (port("SMA"), port("SMA")))
    refused = plan(right=[one("СИ.019"), one("СИ.044")])
    assert refused["code"] == "no_fixture_file" and "У оснастки СИ.044 нет своего файла .s2p" in refused["message"]
    short = [f for f in points if f <= 6e9]
    ids["СИ.045"] = card(env, "СИ.045", (port("SMA"), port("SMA")), data=network(short, 6.0))
    assert "Оснастка СИ.045: файл снят до" in plan(right=[one("СИ.019"), one("СИ.045")])["message"]
    ids["СИ.046"] = card(env, "СИ.046", (port("SMA"), port("SMA")), data=network(points, 7.0),
                         day=env["clock"].now - timedelta(days=400))
    refused = plan(right=[one("СИ.019"), one("СИ.046")])
    assert refused["code"] == "adapter_uncharacterized" and refused["message"].startswith(
        "Сначала померьте переход СИ.046 заново: замер перехода СИ.046 от ") and "старше 12 мес." in refused["message"]
    # at most three per side
    four = [one("СИ.008"), one("СИ.041", True), one("СИ.008"), one("СИ.041", True)]
    post(env, session_path(bench_.view, "/plan"), {"target": {**bench_.target, "left": four}}, 422)
    assert plan() == {}
