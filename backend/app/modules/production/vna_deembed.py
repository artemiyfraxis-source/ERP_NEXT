"""The stand adapters removed by S2VNA itself (owner 02.12.2026) and the cross-check of that against ERP.

ERP removes the stand adapters on its own (T-matrices on the session points, СТО ФРАК-002-2026 п. 12.5) — that stays
the reference result. Besides, the agent loads one network per VNA port into the S2VNA fixture simulator (Analysis →
Fixture Simulator → De-Embedding), so the live S2VNA screen shows the item without the adapters («на ВАЦ брак, в ERP
годно» is gone), and returns the instrument's de-embedded sweep next to the raw one. ERP compares the two here.

S2VNA takes one Touchstone .s2p per port (Planar «S2VNA Programming Manual», CALCulate<Ch>:FSIMulator:SENDed:DEEMbed:
PORT<Pt>:USER:FILename; the same S2VNA help is published at coppermountaintech.com/help-s2/calcfsimsenddeemportuserfil.html).
The manual does not draw the orientation of that file: we follow the ENA fixture-simulator convention S2VNA copies —
the network's port 1 faces the VNA port, its port 2 faces the item — and the cross-check below proves it on the bench
(a wrong orientation of an asymmetric adapter shows as a VSWR difference on its port).
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .vna_dsp import TwoPort, VnaDataError, cascade, db, remove_fixture_chains, same_frequency, vswr, write_touchstone
from .vna_sessions import fingerprint

# Above these the instrument and ERP disagree (owner 02.12.2026: «понять, кто косячит»). Both de-embed the same files on
# the same points, so a healthy pair differs by rounding only; the S2VNA repeatability alone is ≤ 0,001 КСВН (16.11).
VSWR_TOLERANCE = 0.005
LOSS_TOLERANCE_DB = 0.02
SMOOTH_POINTS = 5   # the difference of two sweeps is averaged over this many neighbouring points (review #1112)
# The instrument's de-embedded sweep beside the raw artifact of the same capture command (never judged).
DEEMBED_FILE = "s2vna-deembedded.s2p"
PORT_OF_TRACE = {"S11": 1, "S22": 2}


def swapped(data: TwoPort) -> TwoPort:
    """The same two-port seen from its other side (S11↔S22, S21↔S12)."""
    return TwoPort(data.frequencies, data.s22, data.s12, data.s21, data.s11)


def port_networks(left: Sequence[TwoPort], right: Sequence[TwoPort]) -> dict[int, TwoPort]:
    """The network S2VNA de-embeds on each port, port 1 toward that VNA port.

    `left` / `right` are ERP's chains (vna_dsp.remove_fixture_chains): from VNA port 1 / port 2 toward the item, every
    fixture with its port 1 toward VNA port 1. The port-1 network is the left cascade as is; the right cascade
    (T_r2·T_r1, port 1 toward the item) is turned so that its port 1 faces VNA port 2."""
    networks = {}
    if left:
        networks[1] = cascade(list(left))
    if right:
        networks[2] = swapped(cascade(list(reversed(right))))
    return networks


def erp_reference(raw: TwoPort, networks: dict[int, TwoPort]) -> TwoPort:
    """ERP's own T-matrix removal through the networks sent to S2VNA — the same product as the item's chain removal
    (T_l1·T_l2 inverted is T_l2⁻¹·T_l1⁻¹) on the points both cover."""
    stop = min(n.frequencies[-1] for n in networks.values()) if networks else raw.frequencies[-1]
    count = sum(1 for f in raw.frequencies if f <= stop or same_frequency(f, stop))
    cut = TwoPort.from_traces(raw.frequencies[:count], {name: raw.trace(name)[:count] for name in ("S11", "S21", "S12", "S22")})
    left = [_on(networks[1], cut.frequencies)] if 1 in networks else []
    right = [swapped(_on(networks[2], cut.frequencies))] if 2 in networks else []
    return remove_fixture_chains(cut, left, right)


def _on(data: TwoPort, frequencies) -> TwoPort:
    """The network's first points relabelled with the sweep's own frequencies (the same session grid, read back from
    S2VNA with its rounding) — never an interpolation."""
    count = len(frequencies)
    if len(data.frequencies) < count or not all(same_frequency(a, b) for a, b in zip(data.frequencies, frequencies)):
        raise VnaDataError("Сетка цепи поправки не совпадает с замером.")
    return TwoPort.from_traces(frequencies, {name: data.trace(name)[:count] for name in ("S11", "S21", "S12", "S22")})


def deembed_hash(ports: Sequence[dict]) -> str:
    """ERP identity of the de-embedding on S2VNA: which file on which port (none — the fixture simulator off)."""
    return fingerprint(dict(ports=[dict(port=p["port"], sha256=p["sha256"]) for p in sorted(ports, key=lambda p: p["port"])]))


def network_file(network: TwoPort, port: int, adapters: Sequence[str]) -> bytes:
    """The .s2p for S2VNA: ASCII only (comments carry ids, never Cyrillic numbers), full double precision."""
    comments = [f"Fraxis ERP: de-embedding network of VNA port {port}; port 1 faces VNA port {port}, port 2 the item",
                "Adapters from the VNA port: " + ", ".join(adapters)]
    return write_touchstone(network, comments).encode("ascii")


def cross_check(reference: TwoPort, instrument: TwoPort, top_hz: float) -> dict:
    """The largest |ΔVSWR| (S11, S22) and |Δ dB| (S21, S12) between ERP's and S2VNA's de-embedded sweeps up to the
    item's upper frequency, with where it is; «ok» within VSWR_TOLERANCE and LOSS_TOLERANCE_DB.

    The two come from two sweeps taken one after the other (S2VNA's help does not say that toggling the fixture
    simulator recomputes held data), so the trace noise is in the difference too: it is averaged over SMOOTH_POINTS
    neighbouring points before the maximum. A wrong file or orientation shifts the difference over a whole band and
    survives the averaging; sweep-to-sweep noise (≤ 0,001 КСВН, 16.11) does not reach the limits."""
    points = [i for i, f in enumerate(reference.frequencies) if f <= top_hz or same_frequency(f, top_hz)]
    if not points or len(instrument.frequencies) < len(points):
        raise VnaDataError("Сверка с поправкой ВАЦ: нет общих точек частоты.")
    for index in points:
        if not same_frequency(reference.frequencies[index], instrument.frequencies[index]):
            raise VnaDataError("Сверка с поправкой ВАЦ: сетка частот прибора не совпадает с замером.")
    worst = {}
    for kind, traces, measure in (("vswr", ("S11", "S22"), vswr), ("loss", ("S21", "S12"), db)):
        worst[kind] = (0.0, reference.frequencies[points[0]], traces[0])
        for name in traces:
            signed = [_signed(measure(instrument.trace(name)[i]), measure(reference.trace(name)[i])) for i in points]
            for position, delta in enumerate(_smoothed(signed)):
                if abs(delta) > worst[kind][0]:
                    worst[kind] = (abs(delta), reference.frequencies[points[position]], name)
    (dv, fv, tv), (dl, fl, tl) = worst["vswr"], worst["loss"]
    status = "ok" if dv <= VSWR_TOLERANCE and dl <= LOSS_TOLERANCE_DB else "warn"
    check = dict(status=status, vswr_delta=_json(dv), vswr_ghz=fv / 1e9, vswr_trace=tv, loss_delta_db=_json(dl),
                 loss_ghz=fl / 1e9, loss_trace=tl, vswr_tolerance=VSWR_TOLERANCE, loss_tolerance_db=LOSS_TOLERANCE_DB,
                 smoothed_points=SMOOTH_POINTS)
    check["line"] = check_line(check)
    return check


def _signed(a: float, b: float) -> float:
    if a == b:   # both infinite (a full reflection / no transmission) count as the same
        return 0.0
    return math.inf if math.isinf(a) or math.isinf(b) else a - b


def _smoothed(values: list[float]) -> list[float]:
    """Centred moving average over SMOOTH_POINTS (fewer at the band edges); an infinite point stays infinite."""
    half = SMOOTH_POINTS // 2
    out = []
    for index in range(len(values)):
        window = values[max(0, index - half):index + half + 1]
        out.append(math.inf if any(math.isinf(v) for v in window) else sum(window) / len(window))
    return out


def _json(value: float) -> float | None:
    return value if math.isfinite(value) else None


def _comma(value: float, digits: int) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def check_line(check: dict) -> str:
    """«Сверка с поправкой ВАЦ: расхождение КСВН ≤ 0,002 (на 12,4 ГГц), затухания ≤ 0,01 дБ (на 15,0 ГГц) — сходится»
    or a warning naming which looks off; ERP's own calculation stays the result either way."""
    dv, dl = check["vswr_delta"], check["loss_delta_db"]
    vswr_text = "∞" if dv is None else _comma(dv, 3)
    loss_text = "∞" if dl is None else _comma(dl, 2)
    if check["status"] == "ok":
        return (f"Сверка с поправкой ВАЦ: расхождение КСВН ≤ {vswr_text} (на {_comma(check['vswr_ghz'], 1)} ГГц), "
                f"затухания ≤ {loss_text} дБ (на {_comma(check['loss_ghz'], 1)} ГГц) — сходится")
    off = []
    if dv is None or dv > check["vswr_tolerance"]:
        port = PORT_OF_TRACE[check["vswr_trace"]]
        off.append(f"КСВН {check['vswr_trace']} на {vswr_text} (на {_comma(check['vswr_ghz'], 1)} ГГц, допуск "
                   f"{_comma(check['vswr_tolerance'], 3)}) — проверьте переход на порту {port}: файл и сторону к порту")
    if dl is None or dl > check["loss_tolerance_db"]:
        off.append(f"затухание {check['loss_trace']} на {loss_text} дБ (на {_comma(check['loss_ghz'], 1)} ГГц, допуск "
                   f"{_comma(check['loss_tolerance_db'], 2)} дБ) — проверьте файлы переходов на обоих портах")
    return ("Сверка с поправкой ВАЦ не сходится: расходится " + "; ".join(off)
            + ". Результат — по расчёту ERP")
