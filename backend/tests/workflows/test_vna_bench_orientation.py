"""An adapter with two like ends is corrected from the side it is declared to stand by (coordinator, 22.12.2026). Mating
cannot tell how it is turned, and its file is not the same from both sides: the own assembly always took it as measured, the
КБ as its planner had put it, whatever the stand said — an error of the difference of its two reflections."""

import cmath
import math
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.rf_interfaces import RfDetails
from app.modules.production.rf_kit_characterization_infrastructure import RfKitStandardRow
from app.modules.production.vna_bench import reversed_two_port
from app.modules.production.vna_dsp import TwoPort, cascade, read_touchstone
from app.modules.production.vna_session_infrastructure import VnaSessionRepository, VnaSessionRow
from app.workflows import vna_bench_api as bench_api, vna_stand_api as stand_api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows import test_kit_characterization_bench as kit
from tests.workflows.test_kit_characterization_bench import env as kit_env  # noqa: F401
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, calibrate, calibrate_from_waiting, env,  # noqa: F401
                                                env as bench_env, port, post, session_path, state, straight)
from tests.workflows.test_vna_bench_api_more import _kb_session, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_chain_token import press, shown
from tests.workflows.test_vna_bench_stand import _declare_raw
from tests.workflows.test_vna_fixture_chain import card, content_of, dut_network, embed, profile_points
from tests.workflows.test_vna_pair_bench import half, pair_card

OWN = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
SIDES = pytest.mark.parametrize("port_no, turned", [(1, False), (1, True), (2, False), (2, True)])


def lopsided(points):
    """|S11| 0,028 (КСВН 1,058 — within ADP1A 1,06), |S22| 0,002: turned the wrong way, the item is off by КСВН ~0,05."""
    through = [0.98 * cmath.exp(-2j * math.pi * f * 20e-12) for f in points]
    return TwoPort.from_traces(list(points), dict(S11=[0.028] * len(points), S21=through, S12=through, S22=[0.002] * len(points)))


def declare(env, port_no, *links):  # noqa: F811
    return _declare_raw(env, port_no, [dict(instrument_id=str(i), source="picked", **({} if turned is None else {"reversed": turned}))
                                       for i, turned in links])


def behind(env, port_no, *chain):  # noqa: F811
    """What is really on the bench: the item behind these (network, turned) of one port, from the port toward the item."""
    embed(env, *((list(chain), []) if port_no == 1 else ([], list(chain))))


def off(env, top_mhz):  # noqa: F811
    """The largest КСВН error of the last item over its band, against the analytic one."""
    want = {round(one["mhz"], 3): one["vswr"] for one in bench_api._trace(dut_network(profile_points(env)))}
    trace = [one for one in state(env)["session"]["items"][-1]["trace"] if one["mhz"] <= top_mhz]
    assert len(trace) > 100
    return max(abs(one["vswr"] - want[round(one["mhz"], 3)]) for one in trace)


def measured(env, target):  # noqa: F811
    found = shown(env, target)
    assert found["refusal"] is None, found["refusal"]
    press(env, target, found["chain_token"])
    env["stub"].drive()
    return found


def own_bench(env, monkeypatch, port_no):  # noqa: F811
    """An own assembly that needs one вилка – вилка on this port: СИ.061, lopsided."""
    kinds = ("SMA-female", "SMA-male") if port_no == 1 else ("SMA-male", "SMA-female")
    rows = tuple({**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, kinds))
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    calibrate(env)
    return card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))


def kb_bench(env, monkeypatch, grid="own"):  # noqa: F811
    """The real planner: 3,5 мм розетка – розетка and SMA вилка – вилка on each port, all like-ended; the F–F are lopsided.
    → {number: card id}, the target."""
    task_id, _operation, _cards = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    with env["sessions"]() as session:
        ids = {row.inventory_number: row.id for row in session.scalars(select(ProductionInstrumentRow))}
        for number in ("СИ.050", "СИ.051"):
            session.add(ProductionInstrumentFileRow(
                id=uuid4(), instrument_id=ids[number], kind="Прочее", uploaded_at=env["clock"].now + timedelta(minutes=1),
                file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p",
                content=content_of(lopsided([1e6 + 10e6 * i for i in range(1801)])),
                uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()
    for number in ("СИ.054", "СИ.055"):
        _thru_file(env, ids[number], number, 10e6, env["clock"].now)
    if grid == "own":
        _kb_session(env, task_id)
    else:   # a session of the instrument grid: the КБ is planned at every start
        post(env, "/sessions", {"step_mhz": 4.5})
        env["stub"].drive()
        calibrate_from_waiting(env, state(env))
    return ids, dict(kind="assembly", task_id=str(task_id), position=1)


# ---- the correction ---------------------------------------------------------------------------------------------------------

@SIDES
def test_an_own_assembly_is_corrected_from_the_declared_side(env, monkeypatch, port_no, turned):  # noqa: F811
    adapter = own_bench(env, monkeypatch, port_no)
    behind(env, port_no, (lopsided(profile_points(env)), turned))
    declare(env, port_no, (adapter, turned))
    found = measured(env, OWN)
    assert off(env, 6000) < 1e-3
    item = state(env)["session"]["items"][-1]
    assert item["verdict"]["instrument_check"]["status"] == "ok"   # S2VNA took the same side off
    side = port_no if not turned else 3 - port_no
    assert [(a["reversed"], a["side_to_port"]) for a in found["adapters"]] == [(turned, side)]
    assert [a["side_to_port"] for p in found["chain"]["ports"] for a in p["adapters"]] == [side]


@SIDES
def test_a_chain_set_by_hand_is_corrected_from_the_declared_side(env, monkeypatch, port_no, turned):  # noqa: F811
    adapter = own_bench(env, monkeypatch, port_no)
    behind(env, port_no, (lopsided(profile_points(env)), turned))
    declare(env, port_no, (adapter, turned))
    measured(env, {**OWN, "chain1": [], "chain2": [], f"chain{port_no}": [str(adapter)], "chain_confirmed": True})
    assert off(env, 6000) < 1e-3


@pytest.mark.parametrize("grid", ["own", "instrument"])
@SIDES
def test_a_kb_is_corrected_from_the_declared_side(env, monkeypatch, port_no, turned, grid):  # noqa: F811
    """The plan's own chain, two adapters on a port. The planner turns a like-ended one on port 2, so there it is the stand
    that says «as measured» that was corrected the wrong way."""
    ids, target = kb_bench(env, monkeypatch, grid)
    ff, simple = ids[("СИ.050", "СИ.051")[port_no - 1]], ids[("СИ.054", "СИ.055")[port_no - 1]]
    planned = shown(env, target)
    assert [(a["number"], a["reversed"], a["side_to_port"]) for a in planned["adapters"]] == [
        ("СИ.050", False, 1), ("СИ.054", False, 1), ("СИ.051", True, 1), ("СИ.055", True, 1)]
    other = [(lopsided(profile_points(env)), port_no == 1)]   # the F–F of the other port, as planned
    here = [(lopsided(profile_points(env)), turned)]
    embed(env, *((here, other) if port_no == 1 else (other, here)))
    declare(env, port_no, (ff, turned), (simple, port_no == 2))
    found = measured(env, target)
    assert off(env, 3000) < 1e-3
    assert {a["number"]: a["reversed"] for a in found["adapters"]} == {
        "СИ.050": turned if port_no == 1 else False, "СИ.054": False, "СИ.051": turned if port_no == 2 else True, "СИ.055": True}
    assert (found["chain_token"] == planned["chain_token"]) == (turned == (port_no == 2))


@SIDES
def test_a_si_is_corrected_from_the_declared_side(env, port_no, turned):  # noqa: F811
    """Suggested from the stand, and named by a request that does not say the side."""
    calibrate(env)
    points = profile_points(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    item = card(env, "СИ.199", (port(male=False), port()) if port_no == 1 else (port(), port(male=False)))
    behind(env, port_no, (lopsided(points), turned))
    declare(env, port_no, (adapter, turned))
    side = ("left", "right")[port_no - 1]
    target = dict(kind="instrument", instrument_id=str(item))
    suggestion = shown(env, target)["fixture_suggestion"]
    assert suggestion[side] == [dict(instrument_id=str(adapter), reversed=turned)]
    assert [(c["reversed"], c["side_to_port"]) for c in suggestion["choices"][side]] == [(turned, port_no if not turned else 3 - port_no)]
    measured(env, {**target, side: suggestion[side]})
    assert off(env, 18000) < 1e-3
    measured(env, {**target, side: [dict(instrument_id=str(adapter))]})
    assert off(env, 18000) < 1e-3


@pytest.mark.parametrize("turned", [False, True])
def test_a_pair_is_corrected_from_the_declared_side(env, turned):  # noqa: F811
    """СИ.050 and СИ.051 screwed by BNC, СИ.050 behind a lopsided вилка – вилка on port 1: the pair is split at its own ends."""
    straight(env)
    calibrate(env)
    points = profile_points(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    one, two = (pair_card(env, number, (port("BNC", male=male), port("SMA", male=False)), norm_id="")
                for number, male in (("СИ.050", True), ("СИ.051", False)))
    declare(env, 1, (adapter, turned))
    first = reversed_two_port(lopsided(points)) if turned else lopsided(points)
    env["stub"].sweep = lambda profile: content_of(cascade([first, half(points, 0.01, 1), half(points, 0.008, 2)]))
    measured(env, dict(kind="instrument", instrument_id=str(one), pair_with=str(two), left=[dict(instrument_id=str(adapter))]))
    halves = {one["number"]: one["worst_vswr"] for one in state(env)["session"]["items"][-1]["verdict"]["halves"]}
    assert halves == pytest.approx({"СИ.050": 1.01 / 0.99, "СИ.051": 1.008 / 0.992}, abs=1e-3)


@pytest.mark.parametrize("turned", [False, True])
def test_a_measure_behind_a_fixture_is_corrected_from_the_declared_side(kit_env, turned):  # noqa: F811
    """«Характеристика мер»: SHORT-M on a lopsided F–F of port 1. The request that does not say the side takes the stand's."""
    view = kit.open_kit_session(kit_env)
    fixture, piece, short = str(kit_env["ids"]["fa"]), kit_env["pieces"][("SHORT", "male")], kit.GAMMA[("SHORT", "male")]
    itself = lambda f: (0.03 + 0j, 0.97 * kit.delay(f, 50), 0.97 * kit.delay(f, 50), 0.005 + 0j)  # noqa: E731
    kit.sweep(kit_env, view, itself, {"fixture_id": fixture})
    view = declare(kit_env, 1, (fixture, turned))
    kit.sweep(kit_env, view, kit.through((lambda f: itself(f)[::-1]) if turned else itself, short),
              {"standard_id": piece, "fixtures": [{"instrument_id": fixture}]})
    with app.state.production_uow_factory() as uow:
        repository, row = VnaSessionRepository(uow.session), uow.session.scalar(select(VnaSessionRow))
        taken = row.snapshot["characterization"]["captures"][-1]
        artifact = repository.artifact(UUID(taken["command_id"]))
        curve = bench_api._piece_curve(repository, uow.session.get(RfKitStandardRow, UUID(piece)), read_touchstone(
            bytes(artifact.content), artifact.file_name), taken["fixtures"], "low")
        points = list(zip(curve.frequencies, curve.s11))
    assert taken["standard_id"] == piece and [f["reversed"] for f in taken["fixtures"]] == [turned]
    assert max(abs(value - short(f)) for f, value in points) < 1e-3


# ---- a request against the stand -------------------------------------------------------------------------------------------

def test_a_request_that_says_the_other_side_than_the_stand_is_refused(env):  # noqa: F811
    calibrate(env)
    points = profile_points(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    item = card(env, "СИ.199", (port(male=False), port()))
    declare(env, 1, (adapter, True))
    target = dict(kind="instrument", instrument_id=str(item), left=[dict(instrument_id=str(adapter), reversed=False)])
    text = ("СИ.061 на стенде стоит стороной 2 к порту 1, а для замера указан стороной 1 — поверните его на стенде или исправьте "
            "отметку «сторона 2 к ВАЦ»")
    refusal = shown(env, target)["refusal"]
    assert (refusal["code"], refusal["message"]) == ("invalid", text)
    assert press(env, target, expect=409)["detail"] == dict(code="invalid", message=text)
    assert shown(env, {**target, "left": [dict(instrument_id=str(adapter), reversed=True)]})["refusal"] is None


def test_a_measure_named_by_the_other_side_than_the_stand_is_refused(kit_env):  # noqa: F811
    view, networks = kit.open_kit_session(kit_env), kit.fixture_networks()
    fixture = str(kit_env["ids"]["fa"])
    kit.sweep(kit_env, view, networks["fa"], {"fixture_id": fixture})
    view = declare(kit_env, 1, (fixture, True))
    answer = kit.sweep(kit_env, view, None, {"standard_id": kit_env["pieces"][("SHORT", "male")], "fixtures": [
        {"instrument_id": fixture, "reversed": False}]}, expect=422)
    assert answer["detail"]["message"].startswith("СИ.908 на стенде стоит стороной 2 к порту 1, а для замера указан стороной 1")


# ---- another chain: the token, «Повторить», the calibration -----------------------------------------------------------------

def test_a_turned_adapter_is_another_chain_and_the_same_calibration(env, monkeypatch):  # noqa: F811
    adapter = own_bench(env, monkeypatch, 1)
    declare(env, 1, (adapter, False))
    before = shown(env, OWN)
    with env["sessions"]() as session:
        calibrated = session.scalar(select(VnaSessionRow)).snapshot["calibrated_part_hash"]
    env["stub"].errors["capture"] = "ВАЦ не ответил за 120 с на «capture»"
    press(env, OWN, before["chain_token"])
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view = state(env)
    assert view["session"]["state"] == "recovery_required" and view["session"]["can_retry"]
    # Turned on the stand: the lost sweep is behind, «Повторить» cannot correct it from the old side any more.
    turned = declare(env, 1, (adapter, True))
    assert not turned["session"]["can_retry"]
    retry = post(env, session_path(turned, "/retry"), {"version": turned["session"]["version"], "target": OWN,
                                                       "chain_token": before["chain_token"]}, 409)
    assert retry["detail"]["code"] == "stale"
    after = shown(env, OWN)
    assert after["chain_token"] != before["chain_token"]
    # A page that still shows the old side does not start a sweep either, and the refusal says what has changed.
    answer = press(env, OWN, before["chain_token"], expect=409)["detail"]
    assert answer["code"] == "chain_changed" and "порт 1: СИ.061 → СИ.061 (обратно)" in answer["message"]
    with env["sessions"]() as session:   # the adapter stands after the plane: a kept calibration still holds
        assert session.scalar(select(VnaSessionRow)).snapshot["calibrated_part_hash"] == calibrated


# ---- what is not a declaration ------------------------------------------------------------------------------------------------

def test_only_a_confirmed_like_ended_link_says_a_side():
    like, unlike, series = uuid4(), uuid4(), uuid4()
    details = {like: RfDetails((port(), port()), "adapter", True, "Паспорт"),
               unlike: RfDetails((port(), port(male=False)), "adapter", True, "Паспорт"),
               series: RfDetails((port(male=False), port("SMA", male=False)), "adapter", True, "Паспорт")}
    link = lambda key, **more: dict(instrument_id=str(key), reversed=True, set_at=None, source="picked", confirmed=True, **more)  # noqa: E731
    snapshot = lambda **ports: {"stand": dict(mode="two_port", ports={"1": [], "2": [], **ports}, updated_at=None, carried_from=None)}  # noqa: E731
    assert stand_api.declared_turns({}, details) == {} == stand_api.declared_turns(snapshot(), details)
    # 3,5 мм розетка – SMA розетка: the precision end must not land on the item by a flag (review #1548 r4).
    assert stand_api.declared_turns(snapshot(**{"1": [link(unlike), link(series), link(like)]}), details) == {(1, str(like)): True}
    carried = {**link(like), "source": "carried-over", "confirmed": False}
    assert stand_api.declared_turns(snapshot(**{"1": [carried]}), details) == {}
    assert [stand_api.side_to_port(details[like], port_no, turned) for port_no in (1, 2) for turned in (False, True)] == [1, 2, 2, 1]
    assert stand_api.side_to_port(details[unlike], 1, True) is None is stand_api.side_to_port(None, 1, True)


def test_the_stand_says_the_side_of_a_like_ended_link(env):  # noqa: F811
    calibrate(env)
    like = card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))
    unlike = card(env, "СИ.062", (port(), port(male=False)), data=lopsided(profile_points(env)))
    links = declare(env, 1, (like, True), (unlike, False))["stand"]["links"][0]["links"]
    assert [(one["reversed"], one["side_to_port"]) for one in links] == [(True, 2), (False, None)]
    assert declare(env, 1, (like, None))["stand"]["links"][0]["links"][0]["side_to_port"] == 1


def test_a_turn_in_place_is_a_new_putting_on(env):  # noqa: F811
    """«Стоит с» tells whether an adapter was on before a pair's last sweep: turned, it was taken off and put on again. A flag of
    an adapter that has one way to stand is no turn."""
    calibrate(env)
    like, series, unlike = (_stand_card(env, number, "Переход", RfDetails(ends, "adapter", True, "Паспорт")) for number, ends in (
        ("СИ.061", (port(), port())), ("СИ.062", (port(male=False), port("SMA", male=False))), ("СИ.063", (port(), port(male=False)))))

    def stands_since(adapter, *turns):
        declare(env, 1)
        found = []
        for turned in turns:
            env["clock"].now += timedelta(minutes=1)
            link, = declare(env, 1, (adapter, turned))["stand"]["links"][0]["links"]
            found.append((link["reversed"], link["set_at"]))
        return found
    for adapter, turns_it in ((like, True), (series, True), (unlike, False)):
        first, same, turned, back = stands_since(adapter, False, False, True, False)
        assert same == first and (turned[1] > same[1]) == turns_it == (back[1] > turned[1]), (adapter, first, turned)


def test_an_undeclared_adapter_stands_as_the_own_assembly_always_took_it(env, monkeypatch):  # noqa: F811
    """As measured: side 2 toward port 2 (the КБ planner — side 1, above). The window says which side the plan counts on."""
    own_bench(env, monkeypatch, 2)
    assert [(a["number"], a["reversed"], a["side_to_port"]) for a in shown(env, OWN)["adapters"]] == [("СИ.061", False, 2)]
