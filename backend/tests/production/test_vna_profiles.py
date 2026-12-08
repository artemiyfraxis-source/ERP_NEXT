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


def test_minimum_points_and_capacity_takes_the_vna_maximum():
    """Owner 03.12.2026 (Р-4): more points than the VNA holds → its maximum, the plan stays ready, the band whole."""
    assert profile(length_m=.001)["points"] == 401
    result = profile(max_points=401)
    assert result["status"] == "ready" and not result["problems"] and result["points"] == 401
    assert result["required_points"] > 401 and result["band_mhz"] == [1, 18000]
    step = f"{result['target_step_mhz']:.3f}".replace(".", ",")
    assert result["notes"] == [f"По прил. А.2 нужно {result['required_points']} точек (шаг ≤ {step} МГц), ВАЦ даёт 401 — "
                               f"замер на 401 точках, шаг 44,998 МГц"]
    assert profile()["notes"] == []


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


def test_a_band_above_the_stand_top_is_swept_up_to_it_with_the_note():
    """Owner 03.12.2026 (70К.26.20): a КБ to 26,5 ГГц on the 18 ГГц stand — measured to 18 ГГц, the rest stated."""
    result = derive_profile({**NORM, "bandMhz": [1, 26500]}, length_m=.6, velocity_factor=.7, max_points=100001,
                            instrument_band_ghz=(.0001, 18))
    assert result["status"] == "ready" and not result["problems"]
    assert result["band_mhz"] == [1, 18000] and result["norm_band_mhz"] == [1, 26500] and result["stand_top_mhz"] == 18000
    assert result["limit_line"]["band_mhz"] == [1, 18000]
    assert result["notes"] == ["Выше 18 ГГц не проверяется — предел стенда"]
    # The А.2 grid is counted on the swept band, not on the norm's.
    assert result["required_points"] == profile()["required_points"]
    assert profile()["stand_top_mhz"] is None and profile()["norm_band_mhz"] == [1, 18000]


@pytest.mark.parametrize("vna", [(.001, 6), (.1, 18)])
def test_a_narrower_vna_or_a_band_below_the_vna_start_still_refuses(vna):
    """Only the shop's widest stand is a stand limit; a 6 ГГц VNA or a VNA starting above the band refuses as before."""
    result = derive_profile({**NORM, "bandMhz": [1, 26500]}, length_m=.6, velocity_factor=.7, max_points=100001,
                            instrument_band_ghz=vna)
    assert result["status"] == "blocked" and "Полоса нормы выходит за рабочую полосу ВАЦ" in result["problems"]
