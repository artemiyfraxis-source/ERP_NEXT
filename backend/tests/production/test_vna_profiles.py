import math

import pytest

from app.modules.production.vna_profiles import C_M_S, derive_profile

NORM = {"status": "ok", "bandMhz": [1, 18000], "vswrMax": 1.85}


def profile(**changes):
    args = dict(length_m=.6, velocity_factor=.7, max_points=100001, instrument_band_ghz=(.0001, 18))
    args.update(changes)
    return derive_profile(NORM, **args)


def test_ripple_formula_sampling_limit_and_defaults():
    result = profile()
    ripple = C_M_S * .7 / (2 * .6) / 1e6
    assert result["required_points"] == max(401, math.ceil(17999 / (ripple / 10)) + 1)
    assert result["points"] == result["required_points"]
    assert result["actual_step_mhz"] <= ripple / 10
    assert result["status"] == "ready"
    assert (result["if_bandwidth_hz"], result["power_dbm"], result["format"]) == (1000, -5, "SWR")  # РЭ АКМ ACM2520 табл. 22: не выше −5 дБм (СТО ФРАК-002 ред. 2, 4.2)
    assert not result["smoothing"] and not result["averaging"]
    assert result["limit_line"] == {"band_mhz": [1, 18000], "vswr_max": 1.85}


def test_minimum_points_and_capacity_never_silently_pass():
    assert profile(length_m=.001)["points"] == 401
    result = profile(max_points=401)
    assert result["status"] == "blocked" and result["points"] == 401
    assert result["required_points"] > 401 and result["band_mhz"] == [1, 18000]


@pytest.mark.parametrize("changes", [{"length_m": None}, {"velocity_factor": None}, {"velocity_factor": 1.5},
    {"velocity_factor": 0}, {"velocity_factor": float('nan')}, {"length_m": float('inf')},
    {"max_points": None}, {"instrument_band_ghz": (.001, 6)}, {"instrument_band_ghz": None}])
def test_missing_or_incompatible_inputs_block(changes):
    result = profile(**changes)
    assert result["status"] == "blocked" and result["problems"]


@pytest.mark.parametrize("norm", [{}, {"status": "ok", "vswrMax": 1.3, "bandMhz": [1, None]},
    {"status": "ok", "vswrMax": float('nan'), "bandMhz": [1, 2]}])
def test_incomplete_norm_is_visible(norm):
    assert derive_profile(norm)["status"] == "blocked"


def test_an_own_band_needs_up_to_10001_points_and_a_longer_one_is_refused():
    """СТО ФРАК-002-2026 ред. 3, прил. А.2 (Р-4): a КБ swept on its own ETK band gets the А.2 points up to 10001 even
    when the VNA holds 200001; one that needs more is refused with the owner's words — no automatic sub-bands."""
    from app.modules.production.vna_profiles import ASSEMBLY_MAX_POINTS, ASSEMBLY_TOO_LONG

    def kb(top_mhz):   # 10,492 м, k 0,7: Δf ≈ 1,00007 МГц
        return derive_profile({"status": "ok", "bandMhz": [1, top_mhz], "vswrMax": 1.3}, length_m=10.492,
                              velocity_factor=.7, max_points=200001, instrument_band_ghz=(.0001, 18))

    long = kb(9000)
    assert (long["status"], long["required_points"], long["points"], long["problems"]) == ("ready", 9000, 9000, [])
    too_long = kb(12000)
    assert ASSEMBLY_MAX_POINTS == 10001 and too_long["status"] == "blocked" and too_long["required_points"] == 12000
    assert too_long["problems"] == [f"Нужно 12000 точек, больше 10001: {ASSEMBLY_TOO_LONG}"]
    assert ASSEMBLY_TOO_LONG == "сборка слишком длинная для одной развёртки — разбейте полосу"
