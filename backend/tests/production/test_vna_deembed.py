"""S2VNA de-embedding of the stand adapters and its cross-check against ERP (owner 02.12.2026, agent 2.14.0)."""

import base64
import cmath
import math

import pytest

from app.modules.production import vna_bench as bench
from app.modules.production.vna_bench_protocol import command_args, validate_result_v2
from app.modules.production.vna_deembed import (DEEMBED_FILE, LOSS_TOLERANCE_DB, VSWR_TOLERANCE, cross_check, deembed_hash,
                                                erp_reference, network_file, port_networks, swapped)
from app.modules.production.vna_dsp import TwoPort, read_touchstone, remove_fixture_chains, vswr
from app.modules.production.vna_sessions import Profile

GRID = tuple(1e6 + i * 1e9 for i in range(18))


def network(s11, s22, loss, delay_ns, grid=GRID):
    """An asymmetric passive two-port: different matches on its two sides, a delay, a small loss."""
    through = [loss * cmath.exp(-2j * math.pi * f * delay_ns * 1e-9) for f in grid]
    return TwoPort(grid, [s11 * cmath.exp(-1j * f / 3e9) for f in grid], through, through,
                   [s22 * cmath.exp(-1j * f / 5e9) for f in grid])


DUT = network(0.08, 0.05, 0.95, 0.7)
LEFT = [network(0.04, 0.15, 0.99, 0.12), network(0.02, 0.03, 0.985, 0.2)]   # from VNA port 1 toward the item
RIGHT = [network(0.18, 0.03, 0.98, 0.15)]                                   # from VNA port 2 toward the item


def measured(dut, left, right):
    """What the VNA sees: T = T_l1·T_l2·T_dut·T_r1 (ERP orientation: every fixture with port 1 toward VNA port 1)."""
    from app.modules.production.vna_dsp import cascade

    return cascade([*left, dut, *reversed(right)])


def s2vna(raw, networks, *, turn_port2=True):
    """The instrument with the ENA convention: each port network's port 1 faces its VNA port."""
    right = [swapped(networks[2]) if turn_port2 else networks[2]] if 2 in networks else []
    return remove_fixture_chains(raw, [networks[1]] if 1 in networks else [], right)


def test_port_networks_give_erps_own_removal_of_the_chains():
    raw = measured(DUT, LEFT, RIGHT)
    networks = port_networks(LEFT, RIGHT)
    reference = erp_reference(raw, networks)
    direct = remove_fixture_chains(raw, LEFT, RIGHT)
    for name in ("S11", "S21", "S12", "S22"):
        assert max(abs(a - b) for a, b in zip(reference.trace(name), direct.trace(name))) < 1e-12
        assert max(abs(a - b) for a, b in zip(reference.trace(name), DUT.trace(name))) < 1e-9
    # Port 2's network faces VNA port 2 with its port 1: the adapter's side toward the cable is S11 of the file.
    assert networks[2].s11 == RIGHT[0].s22


def test_identical_de_embedding_differs_by_nothing():
    raw = measured(DUT, LEFT, RIGHT)
    networks = port_networks(LEFT, RIGHT)
    check = cross_check(erp_reference(raw, networks), s2vna(raw, networks), 18e9)
    assert check["status"] == "ok"
    assert check["vswr_delta"] < 1e-9 and check["loss_delta_db"] < 1e-9
    assert check["line"].startswith("Сверка с поправкой ВАЦ: расхождение КСВН ≤ 0,000")
    assert check["line"].endswith("— сходится")


def test_a_network_loaded_the_wrong_way_round_is_named_by_its_port():
    raw = measured(DUT, LEFT, RIGHT)
    networks = port_networks(LEFT, RIGHT)
    check = cross_check(erp_reference(raw, networks), s2vna(raw, networks, turn_port2=False), 18e9)
    assert check["status"] == "warn"
    assert check["vswr_delta"] > 0.05 and check["vswr_trace"] == "S22"
    assert "проверьте переход на порту 2" in check["line"] and "Результат — по расчёту ERP" in check["line"]


def test_only_the_item_band_is_compared():
    raw = measured(DUT, LEFT, RIGHT)
    networks = port_networks(LEFT, RIGHT)
    reference = erp_reference(raw, networks)
    off_above = s2vna(raw, networks, turn_port2=False)
    # Above 1 ГГц the instrument is wrong; up to 1,001 ГГц (the first two points) both agree only if it is right there.
    head = 2
    instrument = TwoPort(GRID, *(list(reference.trace(n)[:head]) + list(off_above.trace(n)[head:])
                                 for n in ("S11", "S21", "S12", "S22")))
    assert cross_check(reference, instrument, GRID[head - 1])["status"] == "ok"
    assert cross_check(reference, instrument, GRID[-1])["status"] == "warn"


@pytest.mark.parametrize("vswr_step,loss_step,status,word", [
    (VSWR_TOLERANCE * 0.9, 0.0, "ok", "сходится"),
    (VSWR_TOLERANCE * 1.2, 0.0, "warn", "КСВН S11"),
    (0.0, LOSS_TOLERANCE_DB * 0.9, "ok", "сходится"),
    (0.0, LOSS_TOLERANCE_DB * 1.5, "warn", "затухание S21"),
])
def test_threshold(vswr_step, loss_step, status, word):
    reference = network(0.05, 0.05, 0.9, 0.1)
    s11 = []
    for value in reference.s11:   # the same phase, a magnitude that moves VSWR by exactly `vswr_step`
        target = vswr(value) + vswr_step
        s11.append(cmath.rect((target - 1) / (target + 1), cmath.phase(value)))
    s21 = [value * 10 ** (-loss_step / 20) for value in reference.s21]
    instrument = TwoPort(GRID, s11, s21, reference.s12, reference.s22)
    check = cross_check(reference, instrument, GRID[-1])
    assert check["status"] == status and word in check["line"]
    assert check["vswr_delta"] == pytest.approx(vswr_step, abs=1e-9)
    assert check["loss_delta_db"] == pytest.approx(loss_step, abs=1e-9)


def test_network_file_is_ascii_touchstone_on_the_same_points():
    content = network_file(port_networks(LEFT, [])[1], 1, ["11111111-1111-1111-1111-111111111111"])
    content.decode("ascii")
    back = read_touchstone(content, "port1.s2p")
    assert back.frequencies == GRID and back.s11 == port_networks(LEFT, [])[1].s11


PROFILE = Profile(start_hz=1e6, stop_hz=18e9, points=2001, if_bandwidth_hz=1000, power_dbm=-5,
                  traces=["S11", "S21", "S12", "S22"], vswr_limit=1.3)


def spec(ports=((1, "a"), (2, "b"))):
    entries = [dict(port=port, sha256=letter * 64, size=1000,
                    adapters=[dict(instrument_id="i" + letter, file_id="f" + letter, sha256="c" * 64, reversed=port == 2)])
               for port, letter in ports]
    return dict(ports=entries, hash=deembed_hash(entries), top_hz=12e9)


def screen_args(deembed):
    screen = bench.fit_screen(bench.Screen.model_validate(dict(split=1, traces=[dict(
        param="S11", format="SWR", scale="auto")])), PROFILE)
    return bench.screen_step(screen, deembed=deembed)["args"]


def test_screen_args_carry_the_de_embedding_only_when_asked():
    assert "deembed" not in screen_args(None)
    assert screen_args(spec())["deembed"]["hash"] == spec()["hash"]
    with pytest.raises(ValueError, match="Отпечаток поправки"):
        command_args(2, "apply_screen", {**screen_args(None), "deembed": {**spec(), "hash": "0" * 64}})
    with pytest.raises(ValueError, match="порт повторяется"):
        twice = [*spec()["ports"], spec()["ports"][0]][:2]
        twice[1] = {**twice[1], "port": 1}
        command_args(2, "apply_screen", {**screen_args(None), "deembed": dict(ports=twice, hash=deembed_hash(twice),
                                                                                top_hz=1e9)})


def receipt(args, **extra):
    return dict(serial="1", screen=args["screen"], screen_hash=args["screen_hash"], **extra)


def test_apply_screen_receipt_confirms_the_de_embedding_or_says_why_not():
    asked = screen_args(spec())
    validate_result_v2("apply_screen", asked, "1", receipt(asked, deembed_hash=spec()["hash"]))
    # S2VNA did not take it (file not accepted, download failed): the item goes on, ERP-only correction.
    saved, _ = validate_result_v2("apply_screen", asked, "1", receipt(asked, deembed_warning="файл не принят"))
    assert saved["deembed_hash"] is None and saved["deembed_warning"] == "файл не принят"
    with pytest.raises(ValueError, match="не ту поправку"):
        validate_result_v2("apply_screen", asked, "1", receipt(asked, deembed_hash="0" * 64))
    off = screen_args(bench.deembed_off(PROFILE))
    validate_result_v2("apply_screen", off, "1", receipt(off))   # nothing to remove: an old agent is fine
    validate_result_v2("apply_screen", off, "1", receipt(off, deembed_hash=off["deembed"]["hash"]))
    plain = screen_args(None)
    with pytest.raises(ValueError):
        validate_result_v2("apply_screen", plain, "1", receipt(plain, deembed_hash=spec()["hash"]))


def artifact(name, rows=2):
    text = "# HZ S RI R 50\n" + "".join(f"{1e6 * (i + 1):g} 0.1 0 0.9 0 0.9 0 0.1 0\n" for i in range(rows))
    return dict(file_name=name, traces=["S11", "S21", "S12", "S22"], content_base64=base64.b64encode(text.encode()).decode())


def test_capture_keeps_the_instrument_sweep_beside_the_raw_one():
    profile = dict(PROFILE.model_dump(mode="json"), points=2, stop_hz=2e6)
    args = bench.capture_step(Profile.model_validate(profile), "e" * 64, "Развёртка", {}, deembed=spec())["args"]
    base = dict(serial="1", profile=args["profile"], correction={t: "COR" for t in profile["traces"]},
                temperatures=dict(vna_c=[30.0]), screen_hash="e" * 64, artifacts=[artifact("measurement.s2p")])
    # S2VNA could not de-embed: the raw sweep alone is accepted, with the reason.
    saved, artifacts = validate_result_v2("capture", args, "1", {**base, "deembed_warning": "поправка не включена"})
    assert len(artifacts) == 1 and saved["deembed_warning"] == "поправка не включена"
    with pytest.raises(ValueError, match="Нет развёртки с поправкой ВАЦ"):
        validate_result_v2("capture", args, "1", {**base, "deembed_hash": spec()["hash"]})
    saved, artifacts = validate_result_v2("capture", args, "1", {**base, "deembed_hash": spec()["hash"],
                                                                  "deembedded": artifact(DEEMBED_FILE)})
    assert [a.file_name for a, _ in artifacts] == ["measurement.s2p", DEEMBED_FILE]
    assert saved["deembedded"]["file_name"] == DEEMBED_FILE and "content_base64" not in saved["deembedded"]
    with pytest.raises(ValueError, match="неполная"):
        validate_result_v2("capture", args, "1", {**base, "deembed_hash": spec()["hash"], "deembedded": artifact("x.s2p")})
    plain = bench.capture_step(Profile.model_validate(profile), "e" * 64, "Развёртка", {},
                               deembed=bench.deembed_off(PROFILE))["args"]
    assert "deembed" not in plain   # nothing removed on the instrument: the capture is as before
    with pytest.raises(ValueError, match="не запрашивалась"):
        validate_result_v2("capture", plain, "1", {**base, "deembed_hash": spec()["hash"], "deembedded": artifact(DEEMBED_FILE)})


def command(op, args=None, status="done", result=None):
    return dict(op=op, args=args or {}, status=status, result=result or {})


def test_the_held_de_embedding_follows_the_agents_receipts():
    on = command("apply_screen", dict(deembed=spec()), result=dict(deembed_hash=spec()["hash"]))
    view = command("apply_screen", {})
    assert bench.held_deembed([on, view])["hash"] == spec()["hash"]
    assert bench.held_deembed([on, command("begin_calibration")]) is None
    assert bench.held_deembed([on, command("apply_profile")]) is None
    off = command("apply_screen", dict(deembed=bench.deembed_off(PROFILE)))
    assert bench.held_deembed([on, off]) is None
    # Not taken by S2VNA, or the screen failed: nothing held — the repeat sets it again.
    assert bench.held_deembed([command("apply_screen", dict(deembed=spec()), result=dict(deembed_warning="нет"))]) is None
    assert bench.held_deembed([command("apply_screen", dict(deembed=spec()), status="failed")]) is None
    # A command that never reached the instrument changed nothing there; one of an unknown fate may have.
    for later in (command("apply_screen", dict(deembed=bench.deembed_off(PROFILE)), status="failed",
                          result=dict(error="ВАЦ: The operation has timed out.")),
                  command("apply_profile", status="failed", result=dict(error="ВАЦ: The operation has timed out."))):
        assert bench.held_deembed([on, later])["hash"] == spec()["hash"]
    hung = command("apply_screen", dict(deembed=bench.deembed_off(PROFILE)), status="failed",
                   result=dict(error="ВАЦ не ответил за 120 с на «apply_screen»; результат неизвестен"))
    assert bench.held_deembed([on, hung]) is None


def test_noise_between_the_two_sweeps_is_averaged_out_but_a_band_shift_is_not():
    reference = network(0.05, 0.05, 0.9, 0.1)
    def vswr_offset(steps):
        s11 = []
        for value, step in zip(reference.s11, steps):
            target = vswr(value) + step
            s11.append(cmath.rect((target - 1) / (target + 1), cmath.phase(value)))
        return TwoPort(GRID, s11, reference.s21, reference.s12, reference.s22)
    spike = [0.0] * len(GRID)
    spike[7] = 0.012                      # one noisy point: 0,012 / 5 after averaging
    assert cross_check(reference, vswr_offset(spike), GRID[-1])["status"] == "ok"
    shift = [0.0] * 6 + [0.012] * 12      # a wrong file over a band
    check = cross_check(reference, vswr_offset(shift), GRID[-1])
    assert check["status"] == "warn" and check["vswr_delta"] == pytest.approx(0.012, abs=1e-9)
