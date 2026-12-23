"""An adapter that can stand either way is corrected from the side said on the stand (coordinator, 22.12.2026). Mating cannot
tell how it is turned, and its file is not the same from both sides: the own assembly always took it as measured, the КБ as its
planner had put it, whatever the stand said — an error of the difference of its two reflections. A side nobody has said is not
«as measured»: each engine keeps its own default (review of #1624)."""

import cmath
import json
import math
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production.infrastructure import ProductionInstrumentFileRow, ProductionInstrumentRow
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.rf_kit_characterization_infrastructure import RfKitStandardRow
from app.modules.production.vna_bench import reversed_two_port
from app.modules.production.vna_dsp import TRACES, TwoPort, cascade, read_touchstone, select_band
from app.modules.production.vna_session_infrastructure import VnaSessionRepository, VnaSessionRow
from app.workflows import vna_bench_api as bench_api, vna_stand_api as stand_api
from app.workflows.coax_vswr_api import CoaxRefs
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.warehouse.test_vna_jobs import capture  # noqa: F401
from tests.workflows import test_kit_characterization_bench as kit
from tests.workflows.test_kit_characterization_bench import env as kit_env  # noqa: F401
from tests.workflows.test_vna_bench_api import (ADHOC_ROWS, calibrate, calibrate_from_waiting, control_heartbeat, env,  # noqa: F401
                                                env as bench_env, port, post, session_path, state, straight)
from tests.workflows.test_vna_bench_api_more import _adapter_assembly, _kb_session, _real_plan_setup, _stand_card, _thru_file
from tests.workflows.test_vna_bench_chain_token import press, shown, worn_to
from tests.workflows.test_vna_bench_stand import _close, _declare_raw
from tests.workflows.test_vna_fixture_chain import card, content_of, dut_network, embed, mating_totals, profile_points
from tests.workflows.test_vna_pair_bench import half, pair_card

OWN = dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)
SIDES = pytest.mark.parametrize("port_no, turned", [(1, False), (1, True), (2, False), (2, True)])
LATEST = select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc())


def lopsided(points):
    """|S11| 0,028 (КСВН 1,058 — within ADP1A 1,06), |S22| 0,002: turned the wrong way, the item is off by КСВН ~0,05. S21 and
    S12 differ by their delay, so that a half-way swap does not cancel itself."""
    there, back = ([0.98 * cmath.exp(-2j * math.pi * f * delay) for f in points] for delay in (20e-12, 24e-12))
    return TwoPort.from_traces(list(points), dict(S11=[0.028] * len(points), S21=there, S12=back, S22=[0.002] * len(points)))


def declare(env, port_no, *links):  # noqa: F811
    return _declare_raw(env, port_no, [dict(instrument_id=str(i), source="picked", **({} if turned is None else {"reversed": turned}))
                                       for i, turned in links])   # None — the request does not say the side


def behind(env, port_no, *chain):  # noqa: F811
    """What is really on the bench: the item behind these (network, turned) of one port, from the port toward the item."""
    embed(env, *((list(chain), []) if port_no == 1 else ([], list(chain))))


def corrected(env):  # noqa: F811
    """The last item without its adapters — the data the server judges, all four parameters."""
    with app.state.production_uow_factory() as uow:
        repository, row = VnaSessionRepository(uow.session), uow.session.scalar(LATEST)
        last = repository.items(row.id)[-1]
        run = next(one for one in bench_api._runs(row) if one["run_id"] == str(last.run_id))
        raw, top = read_touchstone(bytes(repository.artifact(last.command_id).content), "raw.s2p"), run["plan"]["band_mhz"][1] * 1e6
        if run["kind"] == "instrument":
            return bench_api._instrument_data(uow, run, raw)[0]
        if run["kind"] == "adhoc":
            return bench_api._remove_adapters(uow, run["adhoc"].get("adapters") or [], select_band(raw, top), top)
        return bench_api._assembly_data(uow, bench_api._run_assembly(row, run).get("adapters"), raw)


def off(env):  # noqa: F811
    """How far the corrected item is from the real one: the largest |error| of S11, S21, S12, S22 over its band."""
    data = corrected(env)
    want = dut_network(data.frequencies)
    assert len(data.frequencies) > 100
    return max(abs(a - b) for name in TRACES for a, b in zip(data.trace(name), want.trace(name)))


def measured(env, target):  # noqa: F811
    found = shown(env, target)
    assert found["refusal"] is None, found["refusal"]
    press(env, target, found["chain_token"])
    env["stub"].drive()
    return found


def own_bench(env, monkeypatch, port_no, ends=None):  # noqa: F811
    """An own assembly that needs one вилка – вилка on this port: СИ.061, lopsided."""
    kinds = ("SMA-female", "SMA-male") if port_no == 1 else ("SMA-male", "SMA-female")
    rows = tuple({**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, kinds))
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    calibrate(env)
    if ends is None:
        return card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))
    # As in `sma_male_kb`: how the file is applied is under test, not whether it holds.
    monkeypatch.setattr(bench_api, "_adapter_file_problem", lambda *_args: "")
    monkeypatch.setattr(stand_api, "adapter_file_problem", lambda *_args: "")
    key = _stand_card(env, "СИ.061", "Переход", RfDetails(ends, "adapter", True, "Паспорт"))
    lopsided_file(env, key, "СИ.061", profile_points(env))
    return key


def lopsided_file(env, key, number, points):  # noqa: F811
    with env["sessions"]() as session:
        session.add(ProductionInstrumentFileRow(
            id=uuid4(), instrument_id=key, kind="Прочее", uploaded_at=env["clock"].now + timedelta(minutes=1),
            file_name=f"Замер ВАЦ S50180, АКМ, {env['clock'].now:%d.%m.%Y}, {number}.s2p", content=content_of(lopsided(points)),
            uploaded_by=session.scalar(select(IdentityUserRow.id))))
        session.commit()


WIDE = [1e6 + 10e6 * i for i in range(1801)]


def cards_of(env):  # noqa: F811
    with env["sessions"]() as session:
        return {row.inventory_number: row.id for row in session.scalars(select(ProductionInstrumentRow))}


def ff_bench(env, monkeypatch):  # noqa: F811
    """A КБ with a SMA вилка on both sides, both ports opened without the permanent adapters: one розетка – розетка on each —
    СИ.050 and СИ.051 by the plan; СИ.052, lopsided, may replace either. → {number: card id}, the target."""
    task_id, *_ = _real_plan_setup(env, monkeypatch, [])
    rows, coax, rest = CoaxRefs.get(None)
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (tuple({**one, "coaxType": "SMA male"} for one in rows), coax, rest))
    third = card(env, "СИ.052", (port(male=False), port(male=False)))
    lopsided_file(env, third, "СИ.052", WIDE)
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}, "without_port_adapter": [1, 2]})
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    return cards_of(env), dict(kind="assembly", task_id=str(task_id), position=1)


def sides(found):
    return [(a["number"], a["reversed"], a["side_to_port"], a["turnable"]) for a in found["adapters"]]


def kb_bench(env, monkeypatch, grid="own"):  # noqa: F811
    """The real planner: 3,5 мм розетка – розетка and SMA вилка – вилка on each port, all like-ended; the F–F are lopsided.
    → {number: card id}, the target."""
    task_id, _operation, _cards = _real_plan_setup(env, monkeypatch, [("СИ.054", 1), ("СИ.055", 1)])
    ids = cards_of(env)
    for number in ("СИ.050", "СИ.051"):
        lopsided_file(env, ids[number], number, WIDE)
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
    assert off(env) < 1e-3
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
    assert off(env) < 1e-3


@pytest.mark.parametrize("grid", ["own", "instrument"])
@SIDES
def test_a_kb_is_corrected_from_the_declared_side(env, monkeypatch, port_no, turned, grid):  # noqa: F811
    """The plan's own chain, two adapters on a port. The planner turns a like-ended one on port 2, so there it is the stand
    that says «as measured» that was corrected the wrong way."""
    ids, target = kb_bench(env, monkeypatch, grid)
    ff, simple = ids[("СИ.050", "СИ.051")[port_no - 1]], ids[("СИ.054", "СИ.055")[port_no - 1]]
    planned = shown(env, target)
    assert sides(planned) == [("СИ.050", False, 1, True), ("СИ.054", False, 1, True), ("СИ.051", True, 1, True),
                              ("СИ.055", True, 1, True)]
    other = [(lopsided(profile_points(env)), port_no == 1)]   # the F–F of the other port, as planned
    here = [(lopsided(profile_points(env)), turned)]
    embed(env, *((here, other) if port_no == 1 else (other, here)))
    declare(env, port_no, (ff, turned), (simple, port_no == 2))
    found = measured(env, target)
    assert off(env) < 1e-3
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
    assert off(env) < 1e-3
    found = measured(env, {**target, side: [dict(instrument_id=str(adapter))]})
    assert off(env) < 1e-3
    assert sides(found) == [("СИ.061", turned, port_no if not turned else 3 - port_no, True)]


@SIDES
def test_a_pair_is_corrected_from_the_declared_side(env, port_no, turned):  # noqa: F811
    """СИ.050 and СИ.051 screwed by BNC, one of them behind a lopsided вилка – вилка: the pair is split at its own ends."""
    if port_no == 1:
        straight(env)   # СИ.051 sits on the cable of port 2 itself; else СИ.050 (a вилка) on the cable of port 1
    calibrate(env)
    points = profile_points(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    one, two = (pair_card(env, number, (port("BNC", male=male), port("SMA", male=plug)), norm_id="")
                for number, male, plug in (("СИ.050", True, port_no == 2), ("СИ.051", False, False)))
    declare(env, port_no, (adapter, turned))
    beside = reversed_two_port(lopsided(points)) if turned else lopsided(points)
    halves = [half(points, 0.01, 1), half(points, 0.008, 2)]
    env["stub"].sweep = lambda profile: content_of(cascade([beside, *halves] if port_no == 1 else [*halves, beside]))
    measured(env, dict(kind="instrument", instrument_id=str(one), pair_with=str(two),
                       **{("left", "right")[port_no - 1]: [dict(instrument_id=str(adapter))]}))
    said = {one["number"]: one["worst_vswr"] for one in state(env)["session"]["items"][-1]["verdict"]["halves"]}
    assert said == pytest.approx({"СИ.050": 1.01 / 0.99, "СИ.051": 1.008 / 0.992}, abs=1e-3)


def itself(there, back):
    """A fixture of the measures' tests: f → (S11, S21, S12, S22), its ends and its directions differ."""
    return lambda f: (0.03 + 0j, 0.97 * kit.delay(f, there), 0.97 * kit.delay(f, back), 0.005 + 0j)


def taken_piece(kit_env, kind):  # noqa: F811
    """(the last capture, its curve without the fixtures) — as «Сохранить» would keep it."""
    with app.state.production_uow_factory() as uow:
        repository, row = VnaSessionRepository(uow.session), uow.session.scalar(select(VnaSessionRow))
        taken = row.snapshot["characterization"]["captures"][-1]
        assert taken["standard_id"] == kit_env["pieces"][(kind, "male")]
        artifact = repository.artifact(UUID(taken["command_id"]))
        return taken, bench_api._piece_curve(repository, uow.session.get(RfKitStandardRow, UUID(taken["standard_id"])), read_touchstone(
            bytes(artifact.content), artifact.file_name), taken["fixtures"], "low")


@pytest.mark.parametrize("turned", [False, True])
def test_a_measure_behind_a_fixture_is_corrected_from_the_declared_side(kit_env, turned):  # noqa: F811
    """«Характеристика мер»: SHORT-M on a lopsided F–F of port 1. The request that does not say the side takes the stand's."""
    view, fixture = kit.open_kit_session(kit_env), str(kit_env["ids"]["fa"])
    network, short = itself(50, 58), kit.GAMMA[("SHORT", "male")]
    kit.sweep(kit_env, view, network, {"fixture_id": fixture})
    view = declare(kit_env, 1, (fixture, turned))
    kit.sweep(kit_env, view, kit.through((lambda f: network(f)[::-1]) if turned else network, short),
              {"standard_id": kit_env["pieces"][("SHORT", "male")], "fixtures": [{"instrument_id": fixture}]})
    taken, curve = taken_piece(kit_env, "SHORT")
    assert [f["reversed"] for f in taken["fixtures"]] == [turned]
    assert max(abs(value - short(f)) for f, value in zip(curve.frequencies, curve.s11)) < 1e-3


@pytest.mark.parametrize("left, right", [(False, False), (True, False), (False, True), (True, True)])
def test_a_through_between_two_fixtures_is_corrected_from_both_declared_sides(kit_env, left, right):  # noqa: F811
    """THRU-M: СИ.908 on port 1 and СИ.909 on port 2, each lopsided in its own way, each turned or not."""
    view, networks = kit.open_kit_session(kit_env), dict(fa=itself(50, 58), fb=itself(55, 49))
    for key in ("fa", "fb"):
        view = kit.sweep(kit_env, view, networks[key], {"fixture_id": str(kit_env["ids"][key])})
    declare(kit_env, 1, (kit_env["ids"]["fa"], left))
    view = declare(kit_env, 2, (kit_env["ids"]["fb"], right))
    stands = [(lambda f, one=networks[key]: one(f)[::-1]) if turned else networks[key] for key, turned in (("fa", left), ("fb", right))]
    thru = kit.two_port(*kit.THRU["male"])
    kit.sweep(kit_env, view, kit.cascade(stands[0], thru, stands[1]), {
        "standard_id": kit_env["pieces"][("THRU", "male")], "fixtures": [{"instrument_id": str(kit_env["ids"][key])} for key in ("fa", "fb")]})
    taken, curve = taken_piece(kit_env, "THRU")
    assert [f["reversed"] for f in taken["fixtures"]] == [left, right]
    got = zip(curve.frequencies, zip(curve.s11, curve.s21, curve.s12, curve.s22))
    assert max(abs(a - b) for f, values in got for a, b in zip(values, thru(f))) < 1e-3


@pytest.mark.parametrize("turned", [False, True])
@pytest.mark.parametrize("by_hand", [False, True])
def test_a_35_sma_adapter_is_corrected_from_the_declared_side_too(env, monkeypatch, by_hand, turned):  # noqa: F811
    """3,5 мм вилка – SMA вилка mates either way: its file is the same «side 1 toward port 1», so a side said of it counts."""
    adapter = own_bench(env, monkeypatch, 1, (port(), port("SMA")))
    behind(env, 1, (lopsided(profile_points(env)), turned))
    declare(env, 1, (adapter, turned))
    found = measured(env, {**OWN, **(dict(chain1=[str(adapter)], chain2=[], chain_confirmed=True) if by_hand else {})})
    assert off(env) < 1e-3 and sides(found) == [("СИ.061", turned, 2 if turned else 1, True)]
    if by_hand:   # what the item meets is the other connector now: the wear of a precision end is said of the real one
        assert ("прецизионный СИ.061" in "; ".join(found["chain"]["warnings"])) == turned


SMA_F = RfInterface("SMA", "розетка", "гнездо", 50, 18, True, "Паспорт")


def precise_card(env, number, *ends):  # noqa: F811
    """A lopsided 3,5 мм – SMA розетка – розетка."""
    key = _stand_card(env, number, "Переход", RfDetails(ends, "adapter", True, "Паспорт", 0))
    lopsided_file(env, key, number, WIDE)
    return key


def sma_male_kb(env, monkeypatch):  # noqa: F811
    """The real planner for a КБ with a SMA вилка on both sides → its target. No norm covers a 3,5 мм – SMA pair: whether its file
    holds is not under test, how it is applied is."""
    monkeypatch.setattr(bench_api, "_adapter_file_problem", lambda *_args: "")
    monkeypatch.setattr(stand_api, "adapter_file_problem", lambda *_args: "")
    task_id, *_ = _real_plan_setup(env, monkeypatch, [])
    rows, coax, rest = CoaxRefs.get(None)
    monkeypatch.setattr(CoaxRefs, "get", lambda self: (tuple({**one, "coaxType": "SMA male"} for one in rows), coax, rest))
    return dict(kind="assembly", task_id=str(task_id), position=1)


def test_a_kb_is_not_measured_with_a_sma_end_on_the_precision_plane(env, monkeypatch):  # noqa: F811
    """СИ.053 — 3,5 мм розетка – SMA розетка: the planner puts its 3,5 мм end on СИ.006. Said to stand the other way, it is
    refused in words, not corrected as planned; the refusal names the chain as it stands and what may replace it."""
    target = sma_male_kb(env, monkeypatch)
    first, _second = (precise_card(env, number, port(male=False), SMA_F) for number in ("СИ.053", "СИ.057"))
    _kb_session(env, UUID(target["task_id"]))
    planned = shown(env, target)
    assert planned["refusal"] is None and sides(planned) == [("СИ.053", False, 1, True), ("СИ.057", True, 1, True)]
    declare(env, 1, (first, True))
    text = ("СИ.053 на стенде стоит стороной 2 (SMA розетка) к порту 1 (СИ.006, 3,5 мм вилка) — обычный SMA на прецизионный разъём не "
            "ставят: разверните переход и отметьте это на стенде")
    found = shown(env, target)
    assert (found["refusal"]["code"], found["refusal"]["message"]) == ("not_mating", text)
    assert sides(found) == [("СИ.053", True, 2, True), ("СИ.057", True, 1, True)] and not any(a["characterized"] for a in found["adapters"])
    assert {key: [one["number"] for one in found["adapter_choices"][key]] for key in ("port1", "port2")} == {
        key: [one["number"] for one in planned["adapter_choices"][key]] for key in ("port1", "port2")}
    fixed = {number: cards_of(env)[number] for number in ("СИ.006", "СИ.007")}
    before = mating_totals(env, fixed)
    assert press(env, target, expect=409)["detail"]["message"] == text
    # The КБ was connected and comes off: the ends it was screwed onto are worn, as after any joint to be made anew.
    assert {key: total - before.get(key, 0) for key, total in mating_totals(env, fixed).items() if total != before.get(key, 0)} == {
        ("СИ.006", "A"): 1, ("СИ.007", "A"): 1}
    declare(env, 1, (first, False))
    assert shown(env, target)["chain_token"] == planned["chain_token"]


def test_an_adapter_the_stand_has_not_turned_stands_as_planned(env, monkeypatch):  # noqa: F811
    """A session keeps the plan it was opened with, here with the SMA end of СИ.053 on СИ.006. Another adapter is turned, on the other
    port: that is no word about СИ.053, and no reason to refuse because of it."""
    target = sma_male_kb(env, monkeypatch)
    for number in ("СИ.053", "СИ.057"):
        precise_card(env, number, port(male=False), SMA_F)
    _kb_session(env, UUID(target["task_id"]))
    with env["sessions"]() as session:
        row = session.scalar(LATEST)
        kept = json.loads(json.dumps(row.snapshot["assembly"]))
        next(one for one in kept["adapters"] if one["side"] == "left")["reversed"] = True
        row.snapshot = {**row.snapshot, "assembly": kept}
        session.commit()
    plain = cards_of(env)["СИ.050"]   # 3,5 мм розетка – розетка: either end may be on СИ.007
    declare(env, 2, (plain, False))
    found = shown(env, {**target, "port2": str(plain)})
    assert found["refusal"] is None and sides(found) == [("СИ.053", True, 2, True), ("СИ.050", False, 2, True)]


@pytest.mark.parametrize("ends", [(SMA_F, port(male=False)), (port(male=False), SMA_F)], ids=["SMA planned", "3,5 planned"])
def test_a_bare_cable_takes_a_sma_end(env, monkeypatch, ends):  # noqa: F811
    """No permanent adapters: the planner itself may put the SMA end of СИ.049 on the 3,5 мм end of the port cable. So it is no reason
    to refuse — neither when the adapter of the other port is turned, nor when СИ.049 is turned with that end onto the cable."""
    target = sma_male_kb(env, monkeypatch)
    first, second = precise_card(env, "СИ.049", *ends), cards_of(env)["СИ.050"]
    lopsided_file(env, second, "СИ.050", WIDE)
    with env["sessions"]() as session:   # only these two are left to plan with
        session.get(ProductionInstrumentRow, cards_of(env)["СИ.051"]).status = "Не используется"
        session.commit()
    post(env, "/sessions", {"assembly": {"task_id": target["task_id"]}, "without_port_adapter": [1, 2]})
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    planned = shown(env, target)
    assert planned["refusal"] is None and sides(planned) == [("СИ.049", False, 1, True), ("СИ.050", True, 1, True)]
    points = profile_points(env)
    for port_no, links, really in ((2, (second, False), (False, False)), (1, (first, True), (True, False))):
        declare(env, port_no, links)
        embed(env, [(lopsided(points), really[0])], [(lopsided(points), really[1])])
        found = measured(env, target)
        assert sides(found) == [("СИ.049", really[0], 2 if really[0] else 1, True), ("СИ.050", False, 2, True)]
        assert off(env) < 1e-3


@pytest.mark.parametrize("port_no, turned", [(1, True), (2, False)])
def test_a_replacement_keeps_the_connector_the_planner_has_put_on_the_port(env, monkeypatch, port_no, turned):  # noqa: F811
    """СИ.058 lists its ends the other way round than the plan's «3,5 мм розетка – SMA розетка». By mating they are the same, but it
    is its 3,5 мм end, side 2, that goes onto the permanent adapter: offered so, and so corrected while nobody says its side."""
    target = sma_male_kb(env, monkeypatch)
    for number in ("СИ.053", "СИ.057"):
        precise_card(env, number, port(male=False), SMA_F)
    other = precise_card(env, "СИ.058", SMA_F, port(male=False))
    _kb_session(env, UUID(target["task_id"]))
    planned = shown(env, target)
    offered = {one["number"]: (one["reversed"], one["side_to_port"], one["turnable"]) for one in planned["adapter_choices"][f"port{port_no}"]}
    plain = (port_no == 2, 1, True)   # their side 1, a 3,5 мм розетка, is on the port
    assert offered == {"СИ.050": plain, "СИ.051": plain, "СИ.053": plain, "СИ.057": plain, "СИ.058": (turned, 2, True)}
    points = profile_points(env)
    here, there = [(lopsided(points), turned)], [(lopsided(points), port_no == 1)]
    embed(env, *((here, there) if port_no == 1 else (there, here)))
    chosen = measured(env, {**target, f"port{port_no}": str(other)})
    assert sides(chosen)[port_no - 1] == ("СИ.058", turned, 2, True) and off(env) < 1e-3
    declare(env, port_no, (other, None))   # the stand takes it, its side not said
    assert shown(env, target)["chain_token"] == chosen["chain_token"]


# ---- a side nobody has said is not «as measured» (the blocker of the review) --------------------------------------------------

def test_the_old_choice_of_a_port_taken_over_by_the_stand_keeps_the_planned_side(env, monkeypatch):  # noqa: F811
    """СИ.052 was put on port 2 by `/ports`; the first `POST …/stand`, for port 1, writes it into the stand. Nobody was asked
    about its side: the КБ goes on with the planner's, side 1 toward the port."""
    ids, target = ff_bench(env, monkeypatch)
    assert sides(shown(env, target)) == [("СИ.050", False, 1, True), ("СИ.051", True, 1, True)]
    view = state(env)
    post(env, session_path(view, "/ports"), {"version": view["session"]["version"], "port2": str(ids["СИ.052"])})
    before = shown(env, target)
    assert sides(before)[1] == ("СИ.052", True, 1, True)
    taken_over, = declare(env, 1, (ids["СИ.050"], None))["stand"]["links"][1]["links"]
    assert (taken_over["number"], taken_over["confirmed"], taken_over["reversed"], taken_over["side_to_port"], taken_over["turnable"]) == (
        "СИ.052", True, None, None, True)
    after = shown(env, target)
    assert after["chain_token"] == before["chain_token"] and sides(after) == sides(before)
    behind(env, 2, (lopsided(profile_points(env)), True))
    press(env, target, after["chain_token"])
    env["stub"].drive()
    assert off(env) < 1e-3


@SIDES
def test_a_replacement_of_a_kb_adapter_is_offered_with_its_side(env, monkeypatch, port_no, turned):  # noqa: F811
    """`adapter_choices` say the side the КБ would count on; put on the stand with it, or with nothing said, the chain is the
    same; said the other way, it is corrected the other way."""
    ids, target = ff_bench(env, monkeypatch)
    offered = {one["number"]: (one["reversed"], one["side_to_port"], one["turnable"]) for one in shown(env, target)[
        "adapter_choices"][f"port{port_no}"]}
    assert offered == dict.fromkeys(("СИ.050", "СИ.051", "СИ.052"), (port_no == 2, 1, True))
    tokens = []
    for side in (offered["СИ.052"][0], None, turned):
        declare(env, port_no)
        declare(env, port_no, (ids["СИ.052"], side))
        tokens.append(shown(env, target)["chain_token"])
    assert tokens[0] == tokens[1] and (tokens[2] == tokens[0]) == (turned == (port_no == 2))
    standing = {one["number"]: one["reversed"] for one in shown(env, target)["adapter_choices"][f"port{port_no}"]}
    assert standing == {"СИ.050": port_no == 2, "СИ.051": port_no == 2, "СИ.052": turned}   # the one that stands: as said
    behind(env, port_no, (lopsided(profile_points(env)), turned))
    measured(env, target)
    assert off(env) < 1e-3


@pytest.mark.parametrize("port_no", [1, 2])
def test_a_replacement_of_a_precise_adapter_puts_its_precise_end_on_the_port(env, monkeypatch, port_no):  # noqa: F811
    """The plan's own one is 3,5 мм on both ends, СИ.058 «SMA розетка – 3,5 мм розетка» only on side 2: to the port with that one."""
    _ids, target = ff_bench(env, monkeypatch)
    precise_card(env, "СИ.058", SMA_F, port(male=False))
    offered = {one["number"]: (one["reversed"], one["side_to_port"]) for one in shown(env, target)["adapter_choices"][f"port{port_no}"]}
    assert offered["СИ.058"] == (port_no == 1, 2)


@pytest.mark.parametrize("said", ["as the plan says", "nothing"])
def test_a_confirmed_plan_of_a_kb_stays_the_same_chain(env, monkeypatch, said):  # noqa: F811
    """The window puts the proposed chain on the stand: with `adapters[].reversed` or with null, the КБ is what it was."""
    _ids, target = kb_bench(env, monkeypatch)
    planned = shown(env, target)
    for port_no, end in ((1, "A"), (2, "B")):
        declare(env, port_no, *((a["instrument_id"], a["reversed"] if said == "as the plan says" else None)
                                for a in planned["adapters"] if a["end"] == end))
    again = shown(env, target)
    assert again["chain_token"] == planned["chain_token"] and sides(again) == sides(planned)


def test_a_refused_plan_says_the_sides_as_well(env, monkeypatch):  # noqa: F811
    adapter = own_bench(env, monkeypatch, 1)
    declare(env, 1, (adapter, True))
    worn_to(env, adapter, 500, resource=500)
    found = shown(env, {**OWN, "port1": str(adapter)})
    assert found["refusal"]["code"] == "adapter_uncharacterized" and sides(found) == [("СИ.061", True, 2, True)]


@pytest.mark.parametrize("said", [None, True])
def test_the_adapter_to_measure_first_says_its_side(env, monkeypatch, said):  # noqa: F811
    own_bench(env, monkeypatch, 1, ends=(port(), port()))
    with env["sessions"]() as session:
        adapter = cards_of(env)["СИ.061"]
        for one in session.scalars(select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == adapter)):
            session.delete(one)
        session.commit()
    declare(env, 1, (adapter, said))
    first = shown(env, OWN)["adapter_to_measure"]
    assert (first["number"], first["reversed"], first["side_to_port"], first["turnable"]) == (
        ("СИ.061", False, 1, True) if said is None else ("СИ.061", True, 2, True))


def test_a_side_of_the_last_session_counts_once_it_is_confirmed(env, monkeypatch):  # noqa: F811
    """«Из прошлого раза»: the next session is given the stand with its sides, and nobody has said that it still stands so. Till
    then every engine works as with an empty stand and a request is heard; confirmed as it is, it is the stand's word again."""
    adapter = own_bench(env, monkeypatch, 1)
    item = card(env, "СИ.199", (port(male=False), port()))
    declare(env, 1, (adapter, True))
    assert sides(shown(env, OWN)) == [("СИ.061", True, 2, True)]
    _close(env)
    post(env, "/sessions")
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    carried, = state(env)["stand"]["links"][0]["links"]
    assert (carried["number"], carried["reversed"], carried["confirmed"]) == ("СИ.061", True, False)
    assert sides(shown(env, OWN)) == [("СИ.061", False, 1, True)]   # as measured
    said = dict(kind="instrument", instrument_id=str(item), left=[dict(instrument_id=str(adapter), reversed=False)])
    behind(env, 1, (lopsided(profile_points(env)), False))
    assert sides(measured(env, said)) == [("СИ.061", False, 1, True)] and off(env) < 1e-3
    declare(env, 1, (adapter, None))   # «на месте»: its side is the one said then
    assert sides(shown(env, OWN)) == [("СИ.061", True, 2, True)]
    assert shown(env, said)["refusal"]["code"] == "stand_side_differs"


# ---- a side the connectors decide -----------------------------------------------------------------------------------------

def one_way(env, port_no):  # noqa: F811
    """СИ.061, lopsided, вилка – розетка: the cable of the port takes its вилка only — side 2 on port 1, side 1 on port 2, the
    side a default `false` is wrong for."""
    return card(env, "СИ.061", (port(male=False), port()) if port_no == 1 else (port(), port(male=False)),
                data=lopsided(profile_points(env)))


def behind_one_way(env, port_no, pair):  # noqa: F811
    """A СИ, or a pair screwed by BNC, that is behind such an adapter really → its target; the adapter's card."""
    calibrate(env)
    points, adapter = profile_points(env), one_way(env, port_no)
    if not pair:
        behind(env, port_no, (lopsided(points), True))
        return dict(kind="instrument", instrument_id=str(card(env, "СИ.199", (port(), port())))), adapter
    one, two = (pair_card(env, number, (port("BNC", male=male), port("SMA")), norm_id="")
                for number, male in (("СИ.050", True), ("СИ.051", False)))
    beside, halves = reversed_two_port(lopsided(points)), [half(points, 0.01, 1), half(points, 0.008, 2)]
    env["stub"].sweep = lambda profile: content_of(cascade([beside, *halves] if port_no == 1 else [*halves, beside]))
    return dict(kind="instrument", instrument_id=str(one), pair_with=str(two)), adapter


@pytest.mark.parametrize("pair", [False, True], ids=["СИ", "pair"])
@pytest.mark.parametrize("port_no", [1, 2])
def test_a_side_the_connectors_decide_is_not_asked_for(env, port_no, pair):  # noqa: F811
    """Nobody says it: the server takes the only one that mates, the same as when the window says what the mating says. The
    answer names that side always — a refused request that says the other one, too."""
    target, adapter = behind_one_way(env, port_no, pair)

    def named(**said):
        return {**target, ("left", "right")[port_no - 1]: [dict(instrument_id=str(adapter), **said)]}
    found = measured(env, named())
    stands = [("СИ.061", True, 3 - port_no, False)]
    assert sides(found) == stands and found["adapters"][0]["characterized"]
    verdict = state(env)["session"]["items"][-1]["verdict"]
    if pair:
        assert {one["number"]: one["worst_vswr"] for one in verdict["halves"]} == pytest.approx(
            {"СИ.050": 1.01 / 0.99, "СИ.051": 1.008 / 0.992}, abs=1e-3)
    else:
        assert off(env) < 1e-3
    assert shown(env, named(reversed=True))["chain_token"] == found["chain_token"]
    declare(env, port_no, (adapter, None))   # on the stand, its side not said there either
    assert shown(env, named())["chain_token"] == found["chain_token"]
    wrong = shown(env, named(reversed=False))
    assert wrong["refusal"]["message"].startswith("СИ.061 не стыкуется с ") and sides(wrong) == stands
    assert not wrong["adapters"][0]["characterized"]


def test_the_second_adapter_of_a_port_mates_the_first_one(env):  # noqa: F811
    """вилка – вилка on the cable, then «вилка – розетка»: it takes the first one by its розетка, side 2; the cable itself would
    take it by side 1."""
    calibrate(env)
    points = profile_points(env)
    first, second = (card(env, number, faces, data=lopsided(points)) for number, faces in (
        ("СИ.061", (port(), port())), ("СИ.062", (port(), port(male=False)))))
    item = card(env, "СИ.199", (port(male=False), port()))
    behind(env, 1, (lopsided(points), False), (lopsided(points), True))
    found = measured(env, dict(kind="instrument", instrument_id=str(item), left=[
        dict(instrument_id=str(first)), dict(instrument_id=str(second))]))
    assert sides(found) == [("СИ.061", False, 1, True), ("СИ.062", True, 2, False)] and off(env) < 1e-3


@pytest.mark.parametrize("then", ["retry", "again"])
def test_a_lost_sweep_behind_a_one_way_adapter_is_recognised_without_its_side(env, then):  # noqa: F811
    target, adapter = behind_one_way(env, 1, False)
    target = {**target, "left": [dict(instrument_id=str(adapter))]}
    env["stub"].errors["capture"] = LOST
    press(env, target)
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view = state(env)
    if then == "retry":
        post(env, session_path(view, "/retry"), {"version": view["session"]["version"], "target": target})
    else:
        press(env, target)
    env["stub"].drive()
    assert off(env) < 1e-3
    assert mating_totals(env, {"СИ.061": adapter}) == {("СИ.061", end): 1 for end in "AB"}   # one connection


@pytest.mark.parametrize("port_no", [1, 2])
def test_an_adapter_offered_to_an_own_assembly_says_the_side_its_connectors_decide(env, monkeypatch, port_no):  # noqa: F811
    kinds = ("TNC-female", "SMA-male") if port_no == 1 else ("SMA-male", "TNC-female")
    rows = tuple({**one, "Тип/Серия": kind} for one, kind in zip(ADHOC_ROWS, kinds))
    monkeypatch.setattr(bench_api, "_coax_refs", lambda _factory: (rows, (), ()))
    calibrate(env)
    for number, faces in (("СИ.061", (port(), port("TNC"))), ("СИ.062", (port("TNC"), port()))):
        pair_card(env, number, faces, norm_id="")
    found = shown(env, OWN)
    turned = {"СИ.061": port_no == 2, "СИ.062": port_no == 1}   # its 3,5 мм вилка is on the cable
    assert {one["number"]: (one["reversed"], one["side_to_port"], one["turnable"]) for one in found["adapter_choices"][
        f"port{port_no}"]} == {number: (way, 3 - port_no if way else port_no, False) for number, way in turned.items()}


def test_a_replacement_with_unlike_ends_says_the_side_its_connectors_decide(env, monkeypatch):  # noqa: F811
    """The plan's СИ.020 «3,5 мм розетка – N вилка» stands as measured; СИ.021 of the same kind lists its ends the other way."""
    task_id, *_ = _adapter_assembly(env, monkeypatch)
    _stand_card(env, "СИ.021", "Переход", RfDetails((port("N"), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-n-35"))
    post(env, "/sessions", {"assembly": {"task_id": str(task_id)}})
    env["stub"].drive()
    calibrate_from_waiting(env, state(env))
    found = shown(env, dict(kind="assembly", task_id=str(task_id), position=1))
    assert {one["number"]: (one["reversed"], one["side_to_port"], one["turnable"]) for one in found["adapter_choices"]["port1"]} == {
        "СИ.020": (False, 1, False), "СИ.021": (True, 2, False)}
    assert sides(found)[0] == ("СИ.020", False, 1, False)


# ---- a request against the stand -------------------------------------------------------------------------------------------

LOST = "ВАЦ не ответил за 120 с на «capture»"
OTHER_SIDE = "Переход {} на стенде стоит стороной {} к порту {}, а на странице — стороной {}: обновите страницу"


def written(env):  # noqa: F811
    """Everything a refused request must leave as it was: the session with its steps, what is on the cables, the matings."""
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        return (row.version, row.state, row.step, json.dumps([row.snapshot, row.steps], sort_keys=True, default=str),
                session.scalar(select(func.count()).select_from(InstrumentMatingRow)))


@pytest.mark.parametrize("pair", [False, True], ids=["СИ", "pair"])
@pytest.mark.parametrize("port_no", [1, 2])
def test_a_page_that_has_missed_a_turn_is_refused(env, port_no, pair):  # noqa: F811
    """The stand says «turned», the page still says «as measured» — to the plan, the screen, «Измерить» and «Повторить» alike, with
    the cables free and with a lost sweep on them. One code of its own; nothing is written, and the lost connection stays the
    one it was: repeated without a side, it is counted once."""
    if pair and port_no == 1:
        straight(env)
    calibrate(env)
    points, side = profile_points(env), ("left", "right")[port_no - 1]
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    if pair:
        one, two = (pair_card(env, number, (port("BNC", male=male), port("SMA", male=plug)), norm_id="")
                    for number, male, plug in (("СИ.050", True, port_no == 2), ("СИ.051", False, False)))
        halves, beside = [half(points, 0.01, 1), half(points, 0.008, 2)], reversed_two_port(lopsided(points))
        env["stub"].sweep = lambda profile: content_of(cascade([beside, *halves] if port_no == 1 else [*halves, beside]))
        target = dict(kind="instrument", instrument_id=str(one), pair_with=str(two))
    else:
        behind(env, port_no, (lopsided(points), True))
        faces = (port(male=False), port()) if port_no == 1 else (port(), port(male=False))
        target = dict(kind="instrument", instrument_id=str(card(env, "СИ.199", faces)))
    declare(env, port_no, (adapter, True))

    def says(**said):
        return {**target, side: [dict(instrument_id=str(adapter), **said)]}
    detail = dict(code="stand_side_differs", message=OTHER_SIDE.format("СИ.061", 3 - port_no, port_no, port_no))

    def refused_everywhere():
        before, view = written(env), state(env)
        found = shown(env, says(reversed=False))
        assert {key: found["refusal"][key] for key in detail} == detail
        assert [(one["instrument_id"], one["port"]) for one in found["refusal"]["problems"]] == [(str(adapter), port_no)]
        assert sides(found) == [("СИ.061", True, 3 - port_no, True)]   # how it stands, not what the page says
        for path in ("/preview", "/items", "/retry"):
            answer = post(env, session_path(view, path), {"version": view["session"]["version"], "target": says(reversed=False)}, 409)
            assert answer["detail"] == detail, path
        # About another object too: it is not off the cables because of a page that is behind.
        other = {**says(reversed=False), "instrument_id": str(env["ids"]["dut"]), "pair_with": None}
        assert post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": other}, 409)["detail"] == detail
        assert written(env) == before
    refused_everywhere()
    env["stub"].errors["capture"] = LOST
    press(env, says(reversed=True))
    env["stub"].drive()
    del env["stub"].errors["capture"]
    refused_everywhere()
    view = state(env)
    post(env, session_path(view, "/retry"), {"version": view["session"]["version"], "target": says()})
    env["stub"].drive()
    assert mating_totals(env, {"СИ.061": adapter}) == {("СИ.061", end): 1 for end in "AB"}
    verdict = state(env)["session"]["items"][-1]["verdict"]
    if pair:
        assert {one["number"]: one["worst_vswr"] for one in verdict["halves"]} == pytest.approx(
            {"СИ.050": 1.01 / 0.99, "СИ.051": 1.008 / 0.992}, abs=1e-3)
    else:
        assert off(env) < 1e-3


@pytest.mark.parametrize("own", [True, False], ids=["own", "КБ"])
@pytest.mark.parametrize("port_no", [1, 2])
def test_a_page_of_an_assembly_that_has_missed_a_turn_is_refused_by_its_token(env, monkeypatch, port_no, own):  # noqa: F811
    """A КБ and an own assembly have no side to say, but the page sends back the plan it shows: the same refusal, nothing is written."""
    if own:
        target, adapter, number, behind_it = OWN, own_bench(env, monkeypatch, port_no), "СИ.061", ()
    else:
        ids, target = kb_bench(env, monkeypatch)
        number = ("СИ.050", "СИ.051")[port_no - 1]
        adapter, behind_it = ids[number], ((ids[("СИ.054", "СИ.055")[port_no - 1]], port_no == 2),)
    declare(env, port_no, (adapter, False), *behind_it)
    missed = shown(env, target)["chain_token"]
    declare(env, port_no, (adapter, True), *behind_it)
    before, view = written(env), state(env)
    detail = dict(code="stand_side_differs", message=OTHER_SIDE.format(number, 3 - port_no, port_no, port_no))
    for path in ("/items", "/retry"):
        assert post(env, session_path(view, path), {"version": view["session"]["version"], "target": target,
                                                    "chain_token": missed}, 409)["detail"] == detail, path
    assert written(env) == before
    press(env, target, shown(env, target)["chain_token"])
    env["stub"].drive()
    with env["sessions"]() as session:
        run = bench_api._runs(session.scalar(LATEST))[-1]
        links = (run.get("adhoc") or run["assembly"])["adapters"]
    assert next(one["reversed"] for one in links if one["instrument_id"] == str(adapter)) is True


def test_a_measure_of_a_page_that_has_missed_a_turn_is_refused(kit_env):  # noqa: F811
    view, networks = kit.open_kit_session(kit_env), kit.fixture_networks()
    fixture = str(kit_env["ids"]["fa"])
    kit.sweep(kit_env, view, networks["fa"], {"fixture_id": fixture})
    view, before = declare(kit_env, 1, (fixture, True)), written(kit_env)
    piece = {"standard_id": kit_env["pieces"][("SHORT", "male")], "fixtures": [{"instrument_id": fixture, "reversed": False}]}
    detail = dict(code="stand_side_differs", message=OTHER_SIDE.format("СИ.908", 2, 1, 1))
    assert kit.sweep(kit_env, view, None, piece, expect=409)["detail"] == detail
    assert kit.act(kit_env, view, "/retry", {"capture": piece}, expect=409)["detail"] == detail
    assert written(kit_env) == before


@pytest.mark.parametrize("said", [None, True])
@pytest.mark.parametrize("then", ["retry", "again"])
def test_a_lost_sweep_is_recognised_by_a_request_without_a_side(env, said, then):  # noqa: F811
    """The adapter stands turned; the request does not say so. Its sweep is lost: the same request is about the same connection
    — «Повторить» takes it, «Измерить» anew counts it once, the preview of the page leaves it alone."""
    calibrate(env)
    points = profile_points(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(points))
    item = card(env, "СИ.199", (port(male=False), port()))
    behind(env, 1, (lopsided(points), True))
    declare(env, 1, (adapter, True))
    fixture = dict(instrument_id=str(adapter), **({} if said is None else {"reversed": said}))
    target = dict(kind="instrument", instrument_id=str(item), left=[fixture])
    env["stub"].errors["capture"] = LOST
    press(env, target)
    env["stub"].drive()
    del env["stub"].errors["capture"]
    view = state(env)
    view = post(env, session_path(view, "/preview"), {"version": view["session"]["version"], "target": target})
    assert view["session"]["state"] == "recovery_required" and env["stub"].poll() is None
    if then == "retry":
        post(env, session_path(view, "/retry"), {"version": view["session"]["version"], "target": target})
    else:
        press(env, target)
    env["stub"].drive()
    assert off(env) < 1e-3
    assert mating_totals(env, {"СИ.061": adapter, "СИ.199": item}) == {
        (number, end): 1 for number in ("СИ.061", "СИ.199") for end in "AB"}


@pytest.mark.parametrize("then", ["retry", "again"])
def test_a_lost_measure_is_recognised_by_a_request_without_a_side(kit_env, then):  # noqa: F811
    view, fixture, network = kit.open_kit_session(kit_env), str(kit_env["ids"]["fa"]), itself(50, 58)
    kit.sweep(kit_env, view, network, {"fixture_id": fixture})
    view = declare(kit_env, 1, (fixture, True))
    piece = {"standard_id": kit_env["pieces"][("SHORT", "male")], "fixtures": [{"instrument_id": fixture}]}
    before = mating_totals(kit_env, {"СИ.908": UUID(fixture)})
    kit_env["stub"].errors["capture"] = LOST
    kit.sweep(kit_env, view, kit.through(lambda f: network(f)[::-1], kit.GAMMA[("SHORT", "male")]), piece)
    del kit_env["stub"].errors["capture"]
    view = state(kit_env)
    if then == "retry":
        kit.act(kit_env, view, "/retry", {"capture": piece})
    else:
        kit.act(kit_env, view, "/characterization/captures", piece)
    kit_env["stub"].drive()
    taken, _curve = taken_piece(kit_env, "SHORT")
    assert [f["reversed"] for f in taken["fixtures"]] == [True]
    once = {key: total - before.get(key, 0) for key, total in mating_totals(kit_env, {"СИ.908": UUID(fixture)}).items()}
    assert sorted(once.values()) == [1, 1]   # put on the cable once, the measure screwed onto it once


# ---- a refused press: one joint is booked once, whoever says the side ----------------------------------------------------------

def cable_ends(env):  # noqa: F811
    return [sum(mating_totals(env, {"cable": env["ids"][key]}).values()) for key in ("cable1", "cable2")]


def over(env):  # noqa: F811
    """The calibration is over: the object comes off for the АКМ, and its press is a connection no sweep will count."""
    env["clock"].now += timedelta(hours=4, minutes=5)
    control_heartbeat(env["agent"])


@pytest.mark.parametrize("as_list", [True, False])
@pytest.mark.parametrize("who", ["the connectors", "the stand", "nobody"])
def test_a_press_refused_twice_is_one_joint_whoever_says_the_side(env, who, as_list):  # noqa: F811
    """The page leaves the side to the server, reads the plan, names the side it says, leaves it again: one connection all along."""
    calibrate(env)
    if who == "the connectors":
        adapter, item = one_way(env, 1), card(env, "СИ.199", (port(), port()))
    else:
        adapter = card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))
        item = card(env, "СИ.199", (port(male=False), port()))
    if who == "the stand":
        declare(env, 1, (adapter, True))

    def named(**said):
        one = dict(instrument_id=str(adapter), **said)
        return dict(kind="instrument", instrument_id=str(item), left=[one] if as_list else one)
    side = shown(env, named())["adapters"][0]["reversed"]
    assert side is (who != "nobody")
    before = cable_ends(env)
    over(env)
    for said in ({}, {"reversed": side}, {}):
        assert press(env, named(**said), expect=409)["detail"]["code"] == "calibration_expired"
    assert cable_ends(env) == [count + 1 for count in before]


def test_an_adapter_turned_between_two_refused_presses_is_another_joint(env):  # noqa: F811
    """Nothing is on the stand, the page itself says the side: turned, the adapter was taken off its cable and put on anew."""
    calibrate(env)
    adapter = card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))
    item = card(env, "СИ.199", (port(male=False), port()))
    before = cable_ends(env)
    over(env)
    for turned in (False, True, True):
        press(env, dict(kind="instrument", instrument_id=str(item), left=[dict(instrument_id=str(adapter), reversed=turned)]), expect=409)
    assert cable_ends(env) == [count + 2 for count in before]


def test_a_measure_refused_twice_is_one_joint_whoever_says_the_side(kit_env):  # noqa: F811
    view, fixture = kit.open_kit_session(kit_env), str(kit_env["ids"]["fa"])
    kit.sweep(kit_env, view, kit.fixture_networks()["fa"], {"fixture_id": fixture})
    view = declare(kit_env, 1, (fixture, True))
    before = cable_ends(kit_env)
    over(kit_env)
    for said in ({}, {"reversed": True}, {}):
        piece = {"standard_id": kit_env["pieces"][("SHORT", "male")], "fixtures": [{"instrument_id": fixture, **said}]}
        assert kit.act(kit_env, view, "/characterization/captures", piece, 409)["detail"]["code"] == "calibration_expired"
    assert cable_ends(kit_env) == [before[0] + 1, before[1]]   # the fixture on port 1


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
    after = shown(env, OWN)
    assert after["chain_token"] != before["chain_token"]
    # Put anew without a word about its side it stands as measured again: no page has missed a turn, but the plan is another one,
    # and the refusal says what has changed.
    declare(env, 1)
    declare(env, 1, (adapter, None))
    answer = press(env, OWN, after["chain_token"], expect=409)["detail"]
    assert answer["code"] == "chain_changed" and "порт 1: СИ.061 (обратно) → СИ.061" in answer["message"]
    assert shown(env, OWN)["chain_token"] == before["chain_token"]
    with env["sessions"]() as session:   # the adapter stands after the plane: a kept calibration still holds
        assert session.scalar(select(VnaSessionRow)).snapshot["calibrated_part_hash"] == calibrated


# ---- what is not a declaration ------------------------------------------------------------------------------------------------

def test_only_a_side_said_of_a_confirmed_turnable_link_counts():
    like, unlike, series = uuid4(), uuid4(), uuid4()
    details = {like: RfDetails((port(), port()), "adapter", True, "Паспорт"),
               unlike: RfDetails((port(), port(male=False)), "adapter", True, "Паспорт"),
               series: RfDetails((port(male=False), port("SMA", male=False)), "adapter", True, "Паспорт")}
    link = lambda key, side=True, **more: dict(dict(instrument_id=str(key), reversed=side, set_at=None, source="picked",  # noqa: E731
                                                    confirmed=True), **more)
    turns = lambda *links: stand_api.declared_turns({"stand": dict(mode="two_port", ports={"1": list(links), "2": []})}, details)  # noqa: E731
    assert stand_api.declared_turns({}, details) == {} == turns()
    assert turns(link(unlike), link(series), link(like)) == {(1, str(series)): True, (1, str(like)): True}
    assert turns(link(like, False)) == {(1, str(like)): False} and turns(link(like, None)) == {}
    assert turns(link(like, source="carried-over", confirmed=False)) == {}
    # The old `ports` of a session never asked for a side.
    assert [one.reversed for one in stand_api.read_stand({"ports": {"port2": str(like)}})["ports"][2]] == [None]
    view = lambda key, port_no, side: tuple(stand_api.side_view(details.get(key), port_no, side).values())  # noqa: E731
    assert [view(like, port_no, turned) for port_no in (1, 2) for turned in (False, True)] == [(True, 1), (True, 2), (True, 2), (True, 1)]
    assert view(like, 1, None) == (True, None) and view(unlike, 1, True) == (False, 2) and view(unlike, 1, None) == (False, None)


def test_the_stand_says_the_side_of_a_link(env):  # noqa: F811
    calibrate(env)
    like = card(env, "СИ.061", (port(), port()), data=lopsided(profile_points(env)))
    unlike = card(env, "СИ.062", (port(), port(male=False)), data=lopsided(profile_points(env)))
    read = lambda view: [(one["reversed"], one["side_to_port"], one["turnable"]) for one in view["stand"]["links"][0]["links"]]  # noqa: E731
    assert read(declare(env, 1, (like, True), (unlike, False))) == [(True, 2, True), (False, None, False)]
    assert read(declare(env, 1, (like, None))) == [(True, 2, True)]   # said before, not said again: it still stands so
    declare(env, 1)
    assert read(declare(env, 1, (like, None))) == [(None, None, True)]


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
    silent, said, turned = stands_since(like, None, True, False)
    assert silent[0] is None and said == (True, silent[1]) and turned[1] > said[1]   # a side said at last is no turn


def test_an_undeclared_adapter_stands_as_the_own_assembly_always_took_it(env, monkeypatch):  # noqa: F811
    """As measured: side 2 toward port 2 (the КБ planner — side 1, above). The window says which side the plan counts on."""
    own_bench(env, monkeypatch, 2)
    assert sides(shown(env, OWN)) == [("СИ.061", False, 2, True)]
