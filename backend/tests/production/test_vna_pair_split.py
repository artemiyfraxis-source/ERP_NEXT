"""T6: an other-series adapter split out of a back-to-back pair («half split with matched junction»)."""

from __future__ import annotations

import cmath
import math
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.modules.production.vna_dsp import TwoPort, cascade, read_touchstone, write_touchstone
from app.modules.production.vna_pair_split import (
    INNER_FACE_NOTE, MACHINE_PREFIX, RUSSIAN_PREFIX, SplitRefusal, split_file_name, split_info, split_mark, split_pair,
    split_widening,
)

GRID = tuple(1e6 + i * (3e9 - 1e6) / 400 for i in range(401))


def _line(f: float, loss_db: float, delay_s: float) -> complex:
    """A lossy line: |S21| from the loss in dB (growing as √f toward 3 ГГц), phase −2π·f·τ."""
    magnitude = 10 ** (-loss_db * math.sqrt(f / 3e9) / 20)
    return cmath.rect(magnitude, -2 * math.pi * f * delay_s)


def _half(s11, s21, s22) -> TwoPort:
    """A reciprocal two-port from per-frequency functions."""
    return TwoPort(GRID, tuple(s11(f) for f in GRID), tuple(s21(f) for f in GRID), tuple(s21(f) for f in GRID),
                   tuple(s22(f) for f in GRID))


def _close(left: TwoPort, right: TwoPort, tolerance: float) -> float:
    worst = 0.0
    for name in ("S11", "S21", "S12", "S22"):
        worst = max(worst, max(abs(x - y) for x, y in zip(left.trace(name), right.trace(name))))
    assert worst <= tolerance, worst
    return worst


def _end(gamma: float, delay_s: float):
    return lambda f: cmath.rect(gamma, -2 * math.pi * f * delay_s + 0.3)


def test_mirrored_matched_pair_is_recovered_exactly():
    a21 = lambda f: _line(f, 0.15, 1e-9)
    true_a = _half(_end(0.02, 0.2e-9), a21, lambda f: 0j)
    true_b = _half(lambda f: 0j, a21, _end(0.03, 0.4e-9))
    pair = cascade((true_a, true_b))

    split = split_pair(pair)

    _close(split.a, true_a, 1e-12)
    _close(split.b, true_b, 1e-12)
    _close(cascade((split.a, split.b)), pair, 1e-9)
    assert split.reciprocity <= 1e-6 and len(split.points) == len(GRID)
    assert split.gamma_res == pytest.approx(0.03, abs=2e-6)


def test_general_pair_cascades_back_to_the_measurement():
    # |S21| kept ≤ √(1 − |Γ|²) so that each synthetic half stays passive
    true_a = _half(_end(0.04, 0.3e-9), lambda f: 0.995 * _line(f, 0.1, 0.7e-9), _end(0.06, 0.1e-9))
    true_b = _half(_end(0.05, 0.25e-9), lambda f: 0.995 * _line(f, 0.35, 1.3e-9), _end(0.02, 0.5e-9))
    pair = cascade((true_a, true_b))

    split = split_pair(pair)

    _close(cascade((split.a, split.b)), pair, 1e-9)
    assert all(v == 0 for v in split.a.s22) and all(v == 0 for v in split.b.s11)


def test_junction_mismatch_stays_inside_the_residuals():
    c = 0.05
    junction = lambda f: cmath.rect(c, -2 * math.pi * f * 0.05e-9 + 1.1)
    a21 = lambda f: _line(f, 0.1, 0.8e-9)
    b21 = lambda f: _line(f, 0.3, 1.1e-9)
    true_a = _half(_end(0.01, 0.2e-9), a21, junction)
    true_b = _half(junction, b21, _end(0.012, 0.3e-9))
    pair = cascade((true_a, true_b))

    split = split_pair(pair)

    for index in range(len(GRID)):
        assert abs(split.a.s11[index] - true_a.s11[index]) <= split.gamma_res
        assert abs(split.b.s22[index] - true_b.s22[index]) <= split.gamma_res
        assert abs(true_a.s22[index]) <= split.gamma_res and abs(true_b.s11[index]) <= split.gamma_res
        estimated = -20 * math.log10(abs(split.a.s21[index]))
        for true in (true_a, true_b):
            assert abs(-20 * math.log10(abs(true.s21[index])) - estimated) <= split.loss_res_db
    assert split.loss_res_db > 0 and split.asymmetry > 0


def _pair_with(transform) -> TwoPort:
    a21 = lambda f: _line(f, 0.2, 1e-9)
    pair = cascade((_half(lambda f: 0j, a21, lambda f: 0j), _half(lambda f: 0j, a21, lambda f: 0j)))
    s21, s12 = transform(pair)
    return TwoPort(pair.frequencies, pair.s11, s21, s12, pair.s22)


def test_refuses_a_pair_that_is_not_reciprocal():
    pair = _pair_with(lambda p: (p.s21, tuple(v + 0.1 for v in p.s12)))
    with pytest.raises(SplitRefusal, match="Пару нельзя разделить: .*не взаимна") as refused:
        split_pair(pair)
    assert refused.value.code == "not_reciprocal" and isinstance(refused.value, ValueError)


def test_refuses_a_pair_that_is_not_passive():
    pair = _pair_with(lambda p: tuple(tuple(v / abs(v) * 1.01 for v in trace) for trace in (p.s21, p.s12)))
    with pytest.raises(SplitRefusal, match="не пассивный") as refused:
        split_pair(pair)
    assert refused.value.code == "not_passive"


def test_refuses_an_ambiguous_phase_branch():
    a21 = lambda f: _line(f, 0.2, 25e-9)   # t² turns 2·360°·7,5 МГц·25 нс = 135° per point
    pair = cascade((_half(lambda f: 0j, a21, lambda f: 0j), _half(lambda f: 0j, a21, lambda f: 0j)))
    with pytest.raises(SplitRefusal, match="фаза передачи повернулась") as refused:
        split_pair(pair)
    assert refused.value.code == "branch_ambiguous"


def test_phase_branch_follows_a_long_electrical_length():
    a21 = lambda f: _line(f, 0.5, 10e-9)    # t² wraps 60 times over the band, 54° per point
    true_a = _half(lambda f: 0j, a21, lambda f: 0j)
    pair = cascade((true_a, true_a))

    split = split_pair(pair)

    _close(split.a, true_a, 1e-12)
    naive = [cmath.sqrt((p21 + p12) / 2) for p21, p12 in zip(pair.s21, pair.s12)]
    assert max(abs(x - y) for x, y in zip(naive, true_a.s21)) > 1    # the principal root flips sign on the way
    assert max(p.phase_step_deg for p in split.points) < 90


def test_mark_round_trips_through_the_file_comments():
    a21 = lambda f: _line(f, 0.2, 1e-9)
    split = split_pair(cascade((_half(_end(0.03, 0.1e-9), a21, _end(0.02, 0.1e-9)),
                                _half(_end(0.02, 0.1e-9), a21, _end(0.025, 0.2e-9)))))
    partner_id, partner_file = uuid4(), uuid4()

    lines = split_mark("СИ.051", partner_id, partner_file, split)

    assert lines[0].startswith(f"{MACHINE_PREFIX} method=half-split-matched-junction v1; partner=СИ.051 {partner_id}; "
                               f"partner_file={partner_file}; gamma_res=")
    assert lines[1].startswith(RUSSIAN_PREFIX) and "СИ.051" in lines[1]
    text = write_touchstone(split.a, ["Замер ВАЦ S50180", f"S22: {INNER_FACE_NOTE}", *lines])
    comments = [line[1:].strip() for line in text.splitlines() if line.startswith("!")]
    read_touchstone(text, "x.s2p")
    info = split_info(SimpleNamespace(comments=tuple(comments)))
    assert info is not None
    assert (info.method, info.version, info.partner_number, info.partner_id, info.partner_file_id) == (
        "half-split-matched-junction", 1, "СИ.051", partner_id, partner_file)
    assert (info.gamma_res, info.loss_res_db, info.reciprocity, info.asymmetry) == (
        split.gamma_res, split.loss_res_db, split.reciprocity, split.asymmetry)
    assert split_widening(info, 1.25) == split_widening(split, 1.25)
    assert split_info(split_mark("СИ.051", partner_id, None, split)).partner_file_id is None
    assert split_info(["Замер ВАЦ S50180", "Raw=ERP command x"]) is None
    assert split_info(None) is None


def test_widening_follows_the_adapter_rule():
    info = SimpleNamespace(gamma_res=0.05, loss_res_db=0.12345)
    gamma = (1.2 - 1) / 2.2 + 0.05
    widening = split_widening(info, 1.2)
    assert widening.vswr == Decimal(str((1 + gamma) / (1 - gamma) - 1.2)).quantize(Decimal("0.0001"), rounding="ROUND_CEILING")
    assert widening.loss_db == Decimal("0.1235")
    assert split_widening(SimpleNamespace(gamma_res=0.9, loss_res_db=0), 1.5).vswr == Decimal("1000")


def test_split_file_name_keeps_prefix_and_date():
    assert split_file_name("Замер ВАЦ S50180, АКМ, 04.12.2026, СИ.050.s2p", "СИ.051") == (
        "Замер ВАЦ S50180, АКМ, 04.12.2026, СИ.050, деление пары с СИ.051.s2p")
