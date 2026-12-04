"""An adapter of another series measured as a back-to-back pair (T6, main 04.12.2026): «half split with matched junction».

The pair P is A (SMA → foreign series) screwed to B (foreign series → SMA) by their foreign faces, measured after the SMA
fixture chains are removed: port 1 is A's SMA end, port 2 is B's SMA end. With no foreign-series standards the junction
is taken as matched and the transmission is split evenly between the halves, per point:

    t² = (P21 + P12)/2,  |t| = √|t²|,  arg t = unwrap(arg t²)/2 (branch continuous from the first point, ≈ 0 at 1 МГц)
    A = [S11 = P11, S21 = S12 = t, S22 = 0],  B = [S11 = 0, S21 = S12 = t, S22 = P22],  cascade(A, B) = P.

The estimate is not exact, so its residuals widen U: Γ_res = band peak of max(|P11|, |P22|) bounds the reflection the
matched-junction assumption may have misplaced, L_res = peak of ½·|20·lg|t²|| bounds the error of the even loss split.
A symmetric √T split was rejected (singular where P21 ≈ −1), a time-domain split (IEEE P370) needs foreign-series loads.

Pure Python complex arithmetic (no numpy in the project); no I/O. The bench writes each half to its own card with
`split_mark` lines in the file comments; `split_info` reads them back from a stored file.
"""

from __future__ import annotations

import cmath
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from .vna_dsp import TwoPort, VnaDataError, cascade
from .vna_screens import number_text

METHOD = "half-split-matched-junction"
VERSION = 1
MACHINE_PREFIX = "SplitPair:"
# The Russian line of a split file; passports and the public comment whitelist recognise a split half by this prefix.
RUSSIAN_PREFIX = "Получено делением пары (оценка), U расширена"
# The inner (foreign-series) face of a half is not measured on its own: it is written as 0 with this note.
INNER_FACE_NOTE = "не измерена отдельно (принята согласованной)"

PASSIVE_MAX = 1 + 1e-3          # |t²| above this: the pair amplifies — not a passive measurement
BRANCH_STEP_MAX_DEG = 90.0      # arg t² turning more per point: the square-root branch cannot be followed
RECIPROCITY_MAX = 0.05          # |P21 − P12| above this: a bad joint, the pair is not reciprocal
_NO_TRANSMISSION = 1e-6         # |t²| below this: no phase to follow
_CASCADE_TOLERANCE = 1e-9


class SplitRefusal(VnaDataError):
    """The pair cannot be split; the message is shown to the operator as is. `code`: not_passive | branch_ambiguous |
    not_reciprocal | no_transmission."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SplitPoint:
    frequency_hz: float
    t2_magnitude: float          # |t²| = |(P21 + P12)/2|
    phase_step_deg: float        # |Δ arg t²| from the previous point (0 at the first)
    reciprocity: float           # |P21 − P12|
    asymmetry: float             # ||P11| − |P22||


@dataclass(frozen=True)
class PairSplit:
    a: TwoPort                   # port 1 = A's SMA end, port 2 = its foreign face (S22 = 0, not measured)
    b: TwoPort                   # port 1 = B's foreign face (S11 = 0, not measured), port 2 = B's SMA end
    gamma_res: float             # band peak of max(|P11|, |P22|), rounded up to 1e-6
    loss_res_db: float           # peak of ½·|20·lg|t²||, dB, rounded up to 1e-4
    reciprocity: float           # band peak of |P21 − P12|, rounded up to 1e-6
    asymmetry: float             # band peak of ||P11| − |P22||, rounded up to 1e-6 (noted, never refused)
    points: tuple[SplitPoint, ...]


@dataclass(frozen=True)
class SplitInfo:
    """A split half's mark read back from its file comments."""
    method: str
    version: int
    partner_number: str
    partner_id: UUID | None
    partner_file_id: UUID | None
    gamma_res: float
    loss_res_db: float
    reciprocity: float
    asymmetry: float


@dataclass(frozen=True)
class SplitWidening:
    vswr: Decimal                # ΔU added to the VNA's VSWR U (rounded up to 0,0001)
    loss_db: Decimal             # added to the VNA's loss U, dB (rounded up to 0,0001)


def _up(value: float, places: int) -> float:
    return float(Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_CEILING))


def _mhz(hz: float) -> str:
    return f"{number_text(hz / 1e6, 3)} МГц"


def _principal(angle: float) -> float:
    """The angle in (−π, π]."""
    wrapped = math.remainder(angle, 2 * math.pi)
    return math.pi if wrapped == -math.pi else wrapped


def split_pair(pair: TwoPort) -> PairSplit:
    """Halves A and B of the pair on its own grid (the caller cuts the band to min(fmax A, fmax B) first). Refuses a
    pair that is not reciprocal (|P21 − P12| > 0,05), not passive (|t²| > 1 + 1e-3), carries no transmission, or turns
    arg t² by more than 90° per point (the square-root branch is ambiguous)."""
    points: list[SplitPoint] = []
    t_values: list[complex] = []
    unwrapped = previous = 0.0
    for index, frequency in enumerate(pair.frequencies):
        p11, p21, p12, p22 = pair.s11[index], pair.s21[index], pair.s12[index], pair.s22[index]
        t2 = (p21 + p12) / 2
        reciprocity = abs(p21 - p12)
        if reciprocity > RECIPROCITY_MAX:
            raise SplitRefusal("not_reciprocal", f"Пару нельзя разделить: |S21 − S12| = {number_text(reciprocity, 4)} "
                                                 f"> {number_text(RECIPROCITY_MAX, 2)} на {_mhz(frequency)} — плохой "
                                                 "стык, пара не взаимна. Пересоберите пару и повторите замер.")
        magnitude = abs(t2)
        if magnitude > PASSIVE_MAX:
            raise SplitRefusal("not_passive", f"Пару нельзя разделить: передача |S21| = {number_text(magnitude, 4)} "
                                              f"> 1 на {_mhz(frequency)} — замер не пассивный. Проверьте калибровку "
                                              "и оснастку.")
        if magnitude < _NO_TRANSMISSION:
            raise SplitRefusal("no_transmission", f"Пару нельзя разделить: нет передачи через пару на "
                                                  f"{_mhz(frequency)}. Проверьте стык пары.")
        phase = cmath.phase(t2)
        step = 0.0
        if index == 0:
            unwrapped = phase
        else:
            delta = _principal(phase - previous)
            step = abs(math.degrees(delta))
            if step > BRANCH_STEP_MAX_DEG:
                raise SplitRefusal("branch_ambiguous", f"Пару нельзя разделить: фаза передачи повернулась на "
                                                       f"{number_text(step, 1)}° между соседними точками у "
                                                       f"{_mhz(frequency)} (допустимо ≤ 90°). Возьмите больше точек "
                                                       "или более короткую пару.")
            unwrapped += delta
        previous = phase
        t_values.append(cmath.rect(math.sqrt(magnitude), unwrapped / 2))
        points.append(SplitPoint(frequency, magnitude, step, reciprocity, abs(abs(p11) - abs(p22))))
    zeros = (0j,) * len(pair.frequencies)
    t = tuple(t_values)
    a = TwoPort(pair.frequencies, pair.s11, t, t, zeros)
    b = TwoPort(pair.frequencies, zeros, t, t, pair.s22)
    _check_cascade(pair, a, b)
    gamma = max(max(abs(x), abs(y)) for x, y in zip(pair.s11, pair.s22))
    loss = max(abs(10 * math.log10(p.t2_magnitude)) for p in points)
    return PairSplit(a, b, _up(gamma, 6), _up(loss, 4), _up(max(p.reciprocity for p in points), 6),
                     _up(max(p.asymmetry for p in points), 6), tuple(points))


def _check_cascade(pair: TwoPort, a: TwoPort, b: TwoPort) -> None:
    """The halves rebuild the pair with its transmission made reciprocal: [P11, t², t², P22]."""
    joined = cascade((a, b))
    for index in range(len(pair.frequencies)):
        t2 = (pair.s21[index] + pair.s12[index]) / 2
        expected = (pair.s11[index], t2, t2, pair.s22[index])
        got = (joined.s11[index], joined.s21[index], joined.s12[index], joined.s22[index])
        if any(abs(x - y) > _CASCADE_TOLERANCE * max(1.0, abs(x)) for x, y in zip(expected, got)):
            raise VnaDataError(f"Деление пары не сходится с замером на {_mhz(pair.frequencies[index])}.")


def split_widening(split: PairSplit | SplitInfo, vswr: float) -> SplitWidening:
    """U add-ons of a split half judged against the VSWR value `vswr` (СТО 12.5.3, изм. 1, as `_adapter_widening` of the
    bench): Γ_res adds to the Γ of `vswr`, the VSWR it reaches above `vswr` is ΔU (≥ |Γ| 1 — 1000); loss U grows by
    L_res."""
    gamma = (vswr - 1) / (vswr + 1) + float(split.gamma_res)
    if gamma >= 1:
        widened = Decimal("1000")
    else:
        widened = Decimal(str((1 + gamma) / (1 - gamma) - vswr)).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
    loss = Decimal(repr(float(split.loss_res_db))).quantize(Decimal("0.0001"), rounding=ROUND_CEILING)
    return SplitWidening(widened, loss)


def split_mark(partner_number: str, partner_id: UUID | str, partner_file_id: UUID | str | None,
               split: PairSplit) -> list[str]:
    """The comment lines of a half's file: the machine line `split_info` reads back and the Russian line."""
    machine = (f"{MACHINE_PREFIX} method={METHOD} v{VERSION}; partner={partner_number} {partner_id}; "
               f"partner_file={partner_file_id if partner_file_id is not None else '-'}; "
               f"gamma_res={split.gamma_res:.6f}; loss_res_db={split.loss_res_db:.4f}; "
               f"reciprocity={split.reciprocity:.6f}; asymmetry={split.asymmetry:.6f}")
    russian = (f"{RUSSIAN_PREFIX}: пара с {partner_number}, |Γ| стыка ≤ {number_text(split.gamma_res, 4)}, "
               f"потери ±{number_text(split.loss_res_db, 3)} дБ")
    return [machine, russian]


_MACHINE = re.compile(
    re.escape(MACHINE_PREFIX) + r"\s*method=(?P<method>[\w-]+) v(?P<version>\d+);\s*partner=(?P<number>\S+)\s+"
    r"(?P<partner_id>\S+);\s*partner_file=(?P<file>\S+);\s*gamma_res=(?P<gamma>[\d.]+);\s*"
    r"loss_res_db=(?P<loss>[\d.]+);\s*reciprocity=(?P<reciprocity>[\d.]+);\s*asymmetry=(?P<asymmetry>[\d.]+)")


def _uuid(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None


def split_info(comments_or_measured) -> SplitInfo | None:
    """The split mark of a file: its comment lines, or anything with `.comments` (a Characterization). None — the file
    is a direct measurement."""
    comments: Iterable[str] = getattr(comments_or_measured, "comments", comments_or_measured) or ()
    for line in comments:
        found = _MACHINE.search(str(line))
        if found is None:
            continue
        return SplitInfo(found["method"], int(found["version"]), found["number"], _uuid(found["partner_id"]),
                         None if found["file"] == "-" else _uuid(found["file"]), float(found["gamma"]),
                         float(found["loss"]), float(found["reciprocity"]), float(found["asymmetry"]))
    return None


def split_file_name(own_name: str, partner_number: str) -> str:
    """«Замер ВАЦ S50180, АКМ, 04.12.2026, СИ.050.s2p» → «…, СИ.050, деление пары с СИ.051.s2p» (prefix and date stay,
    so the file is still read as a characterization of its date)."""
    stem, dot, extension = own_name.rpartition(".")
    if not dot:
        return f"{own_name}, деление пары с {partner_number}"
    return f"{stem}, деление пары с {partner_number}.{extension}"
