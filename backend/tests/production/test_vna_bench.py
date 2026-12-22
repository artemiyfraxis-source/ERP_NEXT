"""Bench session domain: steps for the v2 agent, screens it accepts, the 11.5 gates and the kit choice."""

from datetime import datetime, timedelta, timezone

import pytest

from app.modules.production import vna_bench as bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.instrument_norms import norm_by_id
from app.modules.production.vna_bench_protocol import ApplyScreenArgs, screen_hash
from app.modules.production.vna_screens import screen

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=timezone(timedelta(hours=3)))
TEMPS = {"vna_c": [30.0, 30.5], "acm_c": 29.8}
SNAPSHOT = dict(profile=bench.adapter_profile().model_dump(mode="json"),
                acm=dict(id="11111111-1111-1111-1111-111111111111", serial="26140008", definition={"role": "auto_calibration"}))


def test_session_steps_follow_the_agent_order():
    """Opening a session: prepare and the profile only — the ACM calibration starts on the «Калибровать АКМ» click
    (01.12.2026: a session that calibrated by itself ran with the ACM off USB). The calibration: the ACM sweep, «Кор»,
    then one device reading — no confidence test, no LOAD (owner 26.11.2026)."""
    assert [s["op"] for s in bench.session_steps(SNAPSHOT)] == ["prepare", "apply_profile"]
    steps = bench.calibration_steps(SNAPSHOT, acm_connected=True)
    assert [s["op"] for s in steps] == ["begin_calibration", "acm_calibrate", "save_calibration", "device_status"]
    assert not any(s["human"] for s in steps)
    assert {s["item"]["kind"] for s in steps} == {"calibration"} and len({s["item"]["run_id"] for s in steps}) == 1
    assert "acm_confidence" not in bench.SESSION_OPS
    assert "0,56 Н·м" in steps[1]["label"]   # SMA cable plug on the 3,5 mm ACM port: the SMA torque (11.2)


def test_what_is_on_s2vna_after_the_steps_so_far():
    """The agent sweeps on the very screen it is asked for and begins a calibration on the profile's own traces only."""
    profile = bench.adapter_profile()
    shown = bench.screen_step(screen("adapter"))
    profiled = bench.step("apply_profile", dict(profile=profile))
    hash_ = shown["args"]["screen_hash"]
    for steps, on_screen, overlaid in (
            ([], None, False), ([profiled], None, False), ([profiled, shown], hash_, True),
            ([profiled, shown, profiled], None, False),                          # the profile takes the screen off
            ([profiled, {**shown, "left": "unsent"}], None, False),              # it never reached the instrument
            ([profiled, shown, {**profiled, "left": "unsent"}], hash_, True),
            ([profiled, {**shown, "left": "unknown"}], None, True),              # half a screen: neither of them
            ([profiled, shown, {**profiled, "left": "refused"}], None, True)):
        assert (bench.shown_screen_hash(steps), bench.profile_overlaid(steps)) == (on_screen, overlaid), steps
        ops = [s["op"] for s in bench.calibration_steps(SNAPSHOT, acm_connected=True, done=steps)]
        assert ops == ["apply_profile"] * overlaid + ["begin_calibration", "acm_calibrate", "save_calibration", "device_status"]
    # What the agent expects a release to name stays the last screen it put on, whatever is shown — unless a later one failed
    # on the instrument: whether the agent kept it as put on, nobody knows, and no name is always accepted.
    assert bench.last_screen_hash([profiled, shown, profiled]) == bench.released_screen_hash([profiled, shown, profiled]) == hash_
    other = {**shown, "args": {**shown["args"], "screen_hash": "e" * 64}}
    assert bench.released_screen_hash([profiled, shown, {**other, "left": "unsent"}]) == hash_
    assert bench.released_screen_hash([profiled, shown, {**other, "left": "unknown"}]) is None
    assert bench.last_screen_hash([profiled, shown, {**other, "left": "unknown"}]) == hash_
    assert bench.released_screen_hash([profiled]) is None


def _cables(*numbers):
    return [dict(instrument_id=f"c{i}", end="B", **({"port_adapter": dict(instrument_id=f"p{i}", inventory_number=n,
                                                                            end="A")} if n else {}))
            for i, n in enumerate(numbers)]


def test_acm_torque_follows_the_port_adapters_in_the_calibration():
    """СТО прил. Б: the ACM on the 3,5 мм port adapters СИ.006/СИ.007 — 3,5 мм to 3,5 мм, 0,9 Н·м; on the SMA cable
    plugs — 0,56 Н·м; each port by its own cable."""
    both = bench.calibration_steps({**SNAPSHOT, "cables": _cables("СИ.006", "СИ.007")})[1]["label"]
    assert "СИ.006 (порт 1) и СИ.007 (порт 2)" in both and "0,9 Н·м" in both and "0,56" not in both
    none = bench.connect_acm_text({**SNAPSHOT, "cables": _cables(None, None)})
    assert none == bench.CONNECT_ACM and "0,56 Н·м" in none and "0,9" not in none
    mixed = bench.connect_acm_text({**SNAPSHOT, "cables": _cables("СИ.006", None)})
    assert "порт 1 АКМ — к внешнему концу СИ.006 (3,5 мм — 3,5 мм, 0,9 Н·м" in mixed
    assert "порт 2 АКМ — к кабелю порта 2 (вилка SMA, 0,56 Н·м)" in mixed
    other = bench.connect_acm_text({**SNAPSHOT, "cables": _cables(None, "СИ.007")})
    assert "порт 1 АКМ — к кабелю порта 1 (вилка SMA, 0,56 Н·м)" in other and "СИ.007 (3,5 мм — 3,5 мм, 0,9 Н·м" in other


def test_item_screens_carry_every_traced_parameter():
    steps = bench.item_steps(bench.adapter_profile(), screen("adapter"), "Развёртка", bench.run("instrument"))
    applied = steps[1]["args"]
    ApplyScreenArgs.model_validate(applied)
    assert steps[2]["args"]["screen_hash"] == applied["screen_hash"]
    assert {t["param"] for t in applied["screen"]["traces"]} >= {"S11", "S21", "S12", "S22"}


def test_fit_screen_adds_hidden_traces_clips_lines_and_drops_markers_outside_the_sweep():
    profile = bench.adapter_profile().model_copy(update=dict(start_hz=1e6, stop_hz=6e9))
    fitted = bench.fit_screen(screen("assembly", band_hz=(1e6, 6e9), assembly_vswr=1.3), profile)
    assert [t.param for t in fitted.traces if not t.hidden] == ["S11", "S21", "S12", "S22"]
    assert not [t for t in fitted.traces if t.hidden]            # the assembly screen already shows all four
    one_port = bench.fit_screen(screen("one_port", band_hz=(1e6, 6e9), assembly_vswr=1.3), profile)
    hidden = [t for t in one_port.traces if t.hidden]            # a screen lacking captured S-parameters gets them hidden
    assert [t.param for t in hidden] == ["S21", "S12", "S22"] and all(t.format == "MLOG" for t in hidden)
    assert all(m <= 6e9 for m in fitted.markers_hz)
    flex = bench.fit_screen(screen("load_check"), profile)
    assert all(seg.stop_hz <= 6e9 for t in flex.traces for seg in t.limits)
    assert screen_hash(flex) != screen_hash(screen("load_check"))


@pytest.mark.parametrize("calibrated,expected", [
    (None, "Нет действующей калибровки"), (NOW - timedelta(hours=4, seconds=1), "Калибровка старше 4 часов"),
    # The completing request began a moment after the one that reads it: an overlap, not a clock set back (22.12.2026).
    (NOW + timedelta(seconds=5), ""), (NOW + timedelta(minutes=1), ""),
    (NOW + timedelta(minutes=2), "Калибровка старше 4 часов"), (NOW - timedelta(hours=3, minutes=59), "")])
def test_calibration_lasts_four_hours(calibrated, expected):
    assert bench.calibration_refusal(calibrated, NOW).startswith(expected)
    if calibrated is not None:   # SQLite returns the moment without its zone
        assert bench.calibration_refusal(calibrated.replace(tzinfo=None), NOW).startswith(expected)


@pytest.mark.parametrize("now,code", [
    (TEMPS, None), ({"vna_c": [31.0, 31.5], "acm_c": 1.0}, None),
    ({"vna_c": [31.01, 30.5], "acm_c": 29.8}, "temperature_drift"),
    ({"vna_c": [None, 30.5], "acm_c": 29.8}, "temperature_unknown"),
    ({"vna_c": [30.0, 30.5], "acm_c": None}, "temperature_unknown"),
    ({"vna_c": [30.0], "acm_c": 29.8}, "temperature_unknown")])
def test_temperature_stays_within_one_degree_and_unknown_never_passes(now, code):
    refusal = bench.temperature_refusal(TEMPS, now)
    assert (bench.refusal_code(refusal) if refusal else None) == code


def test_after_the_calibration_an_unplugged_acm_temperature_is_not_required():
    assert bench.temperature_refusal(TEMPS, {"vna_c": [30.0, 30.5], "acm_c": None}, require_acm=False) == ""
    assert bench.temperature_refusal(TEMPS, {"vna_c": [31.2, 30.5], "acm_c": None}, require_acm=False)   # VNA drift still counts


def test_device_reading_refuses_missing_acm_and_interpolated_correction():
    good = dict(ready=True, acm=dict(serial="26140008"), correction={t: "COR" for t in bench.ALL_TRACES})
    assert bench.device_refusal(good, "26140008", bench.ALL_TRACES) == ""
    # The ACM identity counts only when the calibration is accepted; after it the ACM is unplugged (owner 01.12.2026).
    assert bench.refusal_code(bench.device_refusal({**good, "acm": None}, "26140008", bench.ALL_TRACES,
                                                   at_calibration=True)) == "acm_missing"
    assert bench.device_refusal({**good, "acm": None}, "26140008", bench.ALL_TRACES) == ""
    assert bench.device_refusal({**good, "acm": dict(serial="OTHER")}, "26140008", bench.ALL_TRACES) == ""
    assert bench.refusal_code(bench.device_refusal({**good, "correction": {**good["correction"], "S22": "C?"}},
                                                   "26140008", bench.ALL_TRACES)) == "correction_lost"
    assert bench.refusal_code(bench.device_refusal({**good, "ready": False}, "26140008", bench.ALL_TRACES)) == "not_ready"


def test_upper_frequency_follows_series_norm_and_band():
    profile = bench.adapter_profile()
    assert bench.fmax_hz("Переход BNC-SMA", None, None, profile) == 4e9
    assert bench.fmax_hz("Переход TNC", None, None, profile) == 11e9
    assert bench.fmax_hz("Переход 3,5 мм", None, norm_by_id("adp1a-35"), profile) == 18e9
    assert bench.fmax_hz("Переход N", 12.0, None, profile, requested_ghz=6) == 6e9
    with pytest.raises(ProductionValidationError):
        bench.fmax_hz("Переход BNC", None, None, profile, requested_ghz=6)


def test_kit_choice_needs_the_operator_only_for_several_standards_of_a_type():
    kit = [dict(label="OPEN-F", type="OPEN"), dict(label="SHORT-F", type="SHORT"), dict(label="LOAD-F", type="LOAD"),
           dict(label="MA6666A", type="THRU"), dict(label="MA6666B", type="THRU")]
    with pytest.raises(ProductionValidationError, match="MA6666A, MA6666B"):
        bench.kit_choice(kit, {})
    plan = bench.kit_choice(kit, {"THRU": "MA6666B"})
    assert [(k, p) for k, p, _ in plan] == list(bench.KIT_ORDER) and plan[-1][2]["label"] == "MA6666B"
    with pytest.raises(ProductionValidationError, match="нет меры"):
        bench.kit_choice(kit[1:], {})


def test_read_kit_is_a_typed_v2_op_without_paths_or_slots():
    from app.modules.production.vna_bench_protocol import command_args, validate_result_v2

    assert command_args(2, "read_kit", {"label": "6650F27"}) == {"label": "6650F27"}
    for bad in ({"label": "6650F27", "slot": 28}, {"label": "a\nb"}, {"label": " "}):
        with pytest.raises(ValueError):
            command_args(2, "read_kit", bad)
    with pytest.raises(ValueError):
        command_args(1, "read_kit", {"label": "6650F27"})
    receipt = dict(serial="1", label="6650F27", standards=[dict(label="OPEN-F", type="OPEN", c=[1, 0, 0, 0])])
    saved, _ = validate_result_v2("read_kit", {"label": "6650F27"}, "1", receipt)
    assert saved["standards"][0]["z0"] == 50.0
    with pytest.raises(ValueError, match="другой"):
        validate_result_v2("read_kit", {"label": "6650F27"}, "1", {**receipt, "label": "85033"})
