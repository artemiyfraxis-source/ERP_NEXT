"""Two-port numerics of the VNA bench (port of tools/vna-measure/dsp.ps1): Touchstone 1.x, T-matrix fixture removal,
band cut and the item summary. 50 Ω only; trace order S11, S21, S12, S22.

Fixtures are removed on the measurement's own points. A fixture file on another grid is resampled only when it is
phase-safe (СТО ФРАК-002-2026 ред. 2 изм. 1, 12.5.3): linear real/imag interpolation where S21 turns ≤ 5° per file step,
the first point held below the file start down to 1 МГц, never an extrapolation above the file.
"""

from __future__ import annotations

import cmath
import math
import re
from collections.abc import Iterable, Sequence
from bisect import bisect_left
from dataclasses import dataclass

from .domain import ProductionValidationError

TRACES = ("S11", "S21", "S12", "S22")
_UNITS = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}
_SINGULAR = 1e-15


class VnaDataError(ProductionValidationError):
    """Measurement data that cannot be used: the message is shown to the operator as is."""


def _finite(value: float) -> bool:
    return not (math.isnan(value) or math.isinf(value))


@dataclass(frozen=True)
class TwoPort:
    """A complete two-port sweep: strictly ascending positive frequencies (Hz) and four complex traces."""

    frequencies: tuple[float, ...]
    s11: tuple[complex, ...]
    s21: tuple[complex, ...]
    s12: tuple[complex, ...]
    s22: tuple[complex, ...]

    def __post_init__(self):
        object.__setattr__(self, "frequencies", tuple(float(f) for f in self.frequencies))
        for name in TRACES:
            object.__setattr__(self, name.lower(), tuple(complex(v) for v in getattr(self, name.lower())))
        count = len(self.frequencies)
        if count == 0:
            raise VnaDataError("Нет частотных точек.")
        for name in TRACES:
            if len(self.trace(name)) != count:
                raise VnaDataError(f"Нет полных данных {name}.")
        previous = -1.0
        for index, frequency in enumerate(self.frequencies):
            if not _finite(frequency) or frequency <= 0 or frequency <= previous:
                raise VnaDataError("Частоты должны быть конечными, положительными и строго возрастающими.")
            previous = frequency
            for name in TRACES:
                value = self.trace(name)[index]
                if not _finite(value.real) or not _finite(value.imag):
                    raise VnaDataError(f"Неконечное значение {name} на частоте {frequency:g}.")

    def trace(self, name: str) -> tuple[complex, ...]:
        if name not in TRACES:
            raise VnaDataError(f"Неизвестная трасса {name}.")
        return getattr(self, name.lower())

    @classmethod
    def from_traces(cls, frequencies: Sequence[float], traces: dict[str, Sequence[complex]]) -> TwoPort:
        return cls(tuple(frequencies), *(tuple(traces.get(name, ())) for name in TRACES))


# ---- Touchstone 1.x ----------------------------------------------------------------------------------------------

VALUES_PER_LINE = {1: 3, 2: 9}   # Touchstone 1.x: frequency + N² complex pairs on one line for 1 and 2 ports


def read_touchstone(content: bytes | str, file_name: str = "", ports: int = 2) -> TwoPort:
    """A two-port Touchstone 1.x file: `# HZ|KHZ|MHZ|GHZ S RI|MA|DB R 50`, `!` comments, one frequency per line with
    9 numbers. The port count comes from the extension (`.s1p` = 1, `.s2p` = 2) or the argument; a one-port file, or
    lines whose count does not match it (an .s1p read as a two-port), are refused — never regrouped into records."""
    extension = re.search(r"\.s(\d+)p$", file_name.lower())
    if extension:
        ports = int(extension[1])
    if ports != 2:
        raise VnaDataError(f"Файл на {ports} порт(а): нужен двухпортовый замер .s2p (S11, S21, S12, S22).")
    expected = VALUES_PER_LINE[ports]
    text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
    scale, fmt, tokens = 0.0, "", []
    for raw in text.splitlines():
        line = raw.split("!", 1)[0].strip()
        if not line:
            continue
        if line.startswith("#"):
            if fmt or tokens:
                raise VnaDataError("Повторная строка формата Touchstone.")
            options = line[1:].strip().upper().split()
            if len(options) != 5 or options[1] != "S" or options[2] not in ("RI", "MA", "DB") or options[3] != "R":
                raise VnaDataError("Нужен Touchstone 1.x: # HZ S RI R 50 (также MA/DB и KHZ/MHZ/GHZ).")
            reference = _float(options[4])
            if options[0] not in _UNITS or reference != 50:
                raise VnaDataError("Поддерживаются только S-параметры 50 Ом с известной единицей частоты.")
            scale, fmt = _UNITS[options[0]], options[2]
            continue
        if not fmt or line.startswith("["):
            raise VnaDataError("Неподдерживаемый формат Touchstone; требуется файл двухпортового замера 1.x.")
        values = line.split()
        if len(values) != expected:
            raise VnaDataError(f"Строка «{line[:60]}»: {len(values)} чисел, для двухпортового замера нужно {expected} "
                               "(частота и S11, S21, S12, S22).")
        tokens.extend(values)
    if not fmt or not tokens or len(tokens) % 9:
        raise VnaDataError("Неполная строка двухпортовых данных Touchstone.")
    frequencies, traces = [], {name: [] for name in TRACES}
    for offset in range(0, len(tokens), 9):
        row = []
        for token in tokens[offset:offset + 9]:
            number = _float(re.sub("[dD]", "E", token))
            if number is None:
                raise VnaDataError(f"Некорректное число в Touchstone: {token}.")
            row.append(number)
        frequencies.append(row[0] * scale)
        for index, name in enumerate(TRACES):
            first, second = row[1 + 2 * index], row[2 + 2 * index]
            if fmt == "RI":
                value = complex(first, second)
            else:
                if fmt == "MA" and first < 0:
                    raise VnaDataError("Отрицательный модуль S-параметра.")
                magnitude = 10 ** (first / 20) if fmt == "DB" else first
                value = cmath.rect(magnitude, second * math.pi / 180)
            traces[name].append(value)
    return TwoPort.from_traces(frequencies, traces)


_NUMBER = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def _float(token: str) -> float | None:
    """An invariant-culture number; NaN, ∞, digit separators and decimal commas are refused."""
    if not _NUMBER.match(token):
        return None
    value = float(token)
    return value if _finite(value) else None


def write_touchstone(data: TwoPort, comments: Iterable[str] = ()) -> str:
    """`# HZ S RI R 50` with full double precision; every comment line is prefixed with `!`, so no text becomes data."""
    lines = [f"! {line}" for comment in comments for line in re.split(r"\r?\n", comment)]
    lines.append("# HZ S RI R 50")
    for index, frequency in enumerate(data.frequencies):
        row = [_g17(frequency)]
        for name in TRACES:
            value = data.trace(name)[index]
            row += [_g17(value.real), _g17(value.imag)]
        lines.append(" ".join(row))
    return "\n".join(lines) + "\n"


def _g17(value: float) -> str:
    return format(value, ".17g")


# ---- T-matrix fixture removal ----------------------------------------------------------------------------------
# A 2×2 matrix is the flat tuple (a, b, c, d) of rows [a, b] and [c, d].

Matrix = tuple[complex, complex, complex, complex]


def to_t(s11: complex, s21: complex, s12: complex, s22: complex) -> Matrix:
    if abs(s21) < _SINGULAR:
        raise VnaDataError("Нельзя преобразовать в T-матрицу: S21 близок к нулю.")
    return (s12 - s11 * s22 / s21, s11 / s21, -s22 / s21, 1 / s21)


def from_t(matrix: Matrix) -> tuple[complex, complex, complex, complex]:
    """(S11, S21, S12, S22) of a T-matrix."""
    a, b, c, d = matrix
    if abs(d) < _SINGULAR:
        raise VnaDataError("Вырожденная T-матрица.")
    return (b / d, 1 / d, (a * d - b * c) / d, -c / d)


def multiply(left: Matrix, right: Matrix) -> Matrix:
    a, b, c, d = left
    e, f, g, h = right
    return (a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h)


def invert(matrix: Matrix) -> Matrix:
    a, b, c, d = matrix
    determinant = a * d - b * c
    if abs(determinant) < _SINGULAR:
        raise VnaDataError("Нельзя вычесть оснастку: вырожденная T-матрица.")
    return (d / determinant, -b / determinant, -c / determinant, a / determinant)


def _point(data: TwoPort, index: int) -> tuple[complex, complex, complex, complex]:
    return tuple(data.trace(name)[index] for name in TRACES)


def remove_fixtures(data: TwoPort, left: TwoPort | None = None, right: TwoPort | None = None) -> TwoPort:
    """The DUT between two fixtures: T_dut = T_left⁻¹ · T_measured · T_right⁻¹ at every point of the same grid.

    Orientation: the left fixture has port 1 toward VNA port 1 and port 2 toward the DUT; the right fixture has port 1
    toward the DUT and port 2 toward VNA port 2 — its file must be measured (or reversed) in that orientation."""
    return remove_fixture_chains(data, () if left is None else (left,), () if right is None else (right,))


def remove_fixture_chains(data: TwoPort, left: Sequence[TwoPort] = (), right: Sequence[TwoPort] = ()) -> TwoPort:
    """The DUT behind chains of fixtures: T_measured = T_l1·T_l2·…·T_dut·…·T_r2·T_r1, so T_dut = …·T_l2⁻¹·T_l1⁻¹ ·
    T_measured · T_r1⁻¹·T_r2⁻¹·… on the very same grid. `left` runs from VNA port 1 toward the DUT, `right` from VNA
    port 2 toward the DUT; every fixture is oriented as in `remove_fixtures` (port 1 toward VNA port 1)."""
    for fixture in (*left, *right):
        if len(fixture.frequencies) != len(data.frequencies):
            raise VnaDataError("Сетка частот оснастки не совпадает с замером.")
        if fixture.frequencies != data.frequencies:
            raise VnaDataError("Сетка частот оснастки не совпадает с замером; интерполяция запрещена.")
    if not left and not right:
        return data
    traces = {name: [] for name in TRACES}
    for index in range(len(data.frequencies)):
        matrix = to_t(*_point(data, index))
        for fixture in left:
            matrix = multiply(invert(to_t(*_point(fixture, index))), matrix)
        for fixture in right:
            matrix = multiply(matrix, invert(to_t(*_point(fixture, index))))
        for name, value in zip(TRACES, from_t(matrix)):
            traces[name].append(value)
    return TwoPort.from_traces(data.frequencies, traces)


def cascade(chain: Sequence[TwoPort]) -> TwoPort:
    """One two-port of fixtures in series on the very same grid: T = T_1·T_2·…, the first one's port 1 outside."""
    if not chain:
        raise VnaDataError("Нет оснастки для каскада.")
    first = chain[0]
    for fixture in chain[1:]:
        if fixture.frequencies != first.frequencies:
            raise VnaDataError("Сетка частот оснастки каскада различается; интерполяция запрещена.")
    if len(chain) == 1:
        return first
    traces = {name: [] for name in TRACES}
    for index in range(len(first.frequencies)):
        matrix = to_t(*_point(first, index))
        for fixture in chain[1:]:
            matrix = multiply(matrix, to_t(*_point(fixture, index)))
        for name, value in zip(TRACES, from_t(matrix)):
            traces[name].append(value)
    return TwoPort.from_traces(first.frequencies, traces)


def same_frequency(a: float, b: float) -> bool:
    """One S2VNA grid point read back from two files: within max(1 Гц, 1e-9·f)."""
    return abs(a - b) <= max(1.0, abs(a) * 1e-9)


BAND_EDGE_HZ = 0.5   # a point this far outside a band is on its edge: the sub-hertz precision of an export, not a wider band


def inside_band(hz: float, low_hz: float, high_hz: float) -> bool:
    """Which points of a sweep a КБ is judged by: its record, its passport and the correction of the points inside its band
    (`adapter_band.band_points`) ask it. The bench judges an ADAPTER over the band by its own ±1 Гц (`_judge_adapter`,
    `adapter_band.adapter_band`)."""
    return low_hz - BAND_EDGE_HZ <= hz <= high_hz + BAND_EDGE_HZ


def linear_grid(start_hz: float, stop_hz: float, points: int) -> tuple[float, ...]:
    """The frequencies S2VNA sweeps on a linear profile."""
    step = (stop_hz - start_hz) / (points - 1)
    return tuple(start_hz + step * i for i in range(points))


# СТО ФРАК-002-2026 ред. 2 изм. 1, 12.5.3 (coordinator 01.12.2026): an adapter file is interpolated only where its S21
# turns by no more than this per file step; below its first point it is held down to HOLD_FLOOR_HZ when it starts no
# higher than HOLD_START_MAX_HZ (a passive coaxial adapter is flat there).
PHASE_STEP_LIMIT_DEG = 5.0
HOLD_FLOOR_HZ = 1e6
HOLD_START_MAX_HZ = 10e6


@dataclass(frozen=True)
class Resampled:
    """A fixture file on the measurement's points and how it got there (evidence for the record)."""
    data: TwoPort
    interpolated: bool             # some point lay between file points
    held_from_hz: float | None     # the file start when points below it took the first point
    phase_step_deg: float          # the largest S21 turn per file step over the points used

    @property
    def evidence(self) -> str:
        parts = []
        if self.interpolated:
            parts.append(f"интерполяция Re/Im, шаг фазы S21 ≤ {self.phase_step_deg:.2f}°".replace(".", ","))
        if self.held_from_hz is not None:
            parts.append(f"удержание {_mhz(self.held_from_hz)}→{_mhz(self.data.frequencies[0])} МГц")
        return "; ".join(parts) or "точки файла без пересчёта"


def _mhz(hz: float) -> str:
    return format(round(hz / 1e6, 4), "g").replace(".", ",")


def phase_step_deg(data: TwoPort, low: int = 0, high: int | None = None) -> float:
    """The largest turn of S21 between neighbouring file points `low…high` (the unwrapped phase difference)."""
    s21 = data.s21[low:(len(data.s21) if high is None else high + 1)]
    steps = [abs(math.degrees(cmath.phase(b / a))) if abs(a) > _SINGULAR and abs(b) > _SINGULAR else 180.0
             for a, b in zip(s21, s21[1:])]
    return max(steps, default=0.0)


def resample(data: TwoPort, frequencies: Sequence[float], what: str) -> Resampled:
    """The file at exactly these frequencies: its own points where they coincide, linear real/imag interpolation between
    them when S21 turns ≤ PHASE_STEP_LIMIT_DEG per file step, the first point held below the file start (≤ 10 МГц) down
    to 1 МГц. Refuses above the file's last point, below the hold floor, or for a faster phase."""
    own = data.frequencies
    first, last = own[0], own[-1]
    if not frequencies:
        raise VnaDataError(f"{what}: нет точек частоты")
    if frequencies[-1] > last + max(1.0, last * 1e-9):
        raise VnaDataError(f"{what}: файл снят до {_mhz(last)} МГц, нужно до {_mhz(frequencies[-1])} МГц — "
                           "выше файла не продолжают")
    held = frequencies[0] < first and not same_frequency(frequencies[0], first)
    if held and (first > HOLD_START_MAX_HZ + 1.0 or frequencies[0] < HOLD_FLOOR_HZ - 1.0):
        raise VnaDataError(f"{what}: файл начинается с {_mhz(first)} МГц, нужно с {_mhz(frequencies[0])} МГц — "
                           f"удержание первой точки допускается только от {_mhz(HOLD_START_MAX_HZ)} МГц "
                           f"до {_mhz(HOLD_FLOOR_HZ)} МГц")
    traces = {name: [] for name in TRACES}
    interpolated, used_low, used_high = False, len(own) - 1, 0
    for frequency in frequencies:
        index = bisect_left(own, frequency)
        if index < len(own) and same_frequency(own[index], frequency):
            values, used_low, used_high = _point(data, index), min(used_low, index), max(used_high, index)
        elif index > 0 and same_frequency(own[index - 1], frequency):
            values, used_low, used_high = _point(data, index - 1), min(used_low, index - 1), max(used_high, index - 1)
        elif index == 0:
            values, used_low = _point(data, 0), 0
        else:
            interpolated = True
            used_low, used_high = min(used_low, index - 1), max(used_high, index)
            weight = (frequency - own[index - 1]) / (own[index] - own[index - 1])
            below, above = _point(data, index - 1), _point(data, index)
            values = tuple(a + (b - a) * weight for a, b in zip(below, above))
        for name, value in zip(TRACES, values):
            traces[name].append(value)
    step = phase_step_deg(data, used_low, max(used_high, used_low)) if interpolated else 0.0
    if interpolated and step > PHASE_STEP_LIMIT_DEG:
        turn = f"{step:.1f}".replace(".", ",")
        raise VnaDataError(f"{what}: фаза S21 файла меняется на {turn}° за шаг файла (больше "
                           f"{PHASE_STEP_LIMIT_DEG:g}°) — пересчёт на сетку сеанса не допускается (СТО п. 12.5.3)")
    return Resampled(TwoPort.from_traces(frequencies, traces), interpolated, first if held else None, step)


def on_frequencies(data: TwoPort, frequencies: Sequence[float], what: str) -> TwoPort:
    """The measured points of `data` at exactly these frequencies (a subset of its own grid), relabelled with them —
    never an interpolation: a frequency the file does not hold refuses."""
    chosen, index = [], 0
    for frequency in frequencies:
        while index < len(data.frequencies) and data.frequencies[index] < frequency and not same_frequency(
                data.frequencies[index], frequency):
            index += 1
        if index >= len(data.frequencies) or not same_frequency(data.frequencies[index], frequency):
            raise VnaDataError(f"{what}: в файле нет точки {frequency / 1e6:g} МГц сетки сеанса — интерполяция "
                               "запрещена (СТО п. 12.5.3)")
        chosen.append(index)
        index += 1
    return TwoPort.from_traces(frequencies, {name: [data.trace(name)[i] for i in chosen] for name in TRACES})


# ---- band and summary --------------------------------------------------------------------------------------------

def select_band(data: TwoPort, fmax_hz: float) -> TwoPort:
    """The measured points up to the chosen upper frequency; nothing is resampled."""
    if not _finite(fmax_hz) or fmax_hz <= 0:
        raise VnaDataError("Верхняя частота должна быть конечной и положительной.")
    indexes = [i for i, frequency in enumerate(data.frequencies) if frequency <= fmax_hz]
    if not indexes:
        raise VnaDataError("В выбранном диапазоне нет частотных точек.")
    return TwoPort.from_traces([data.frequencies[i] for i in indexes],
                               {name: [data.trace(name)[i] for i in indexes] for name in TRACES})


def vswr(reflection: complex) -> float:
    magnitude = abs(reflection)
    return math.inf if magnitude >= 1 else (1 + magnitude) / (1 - magnitude)


def db(value: complex) -> float:
    magnitude = abs(value)
    return -math.inf if magnitude <= 0 else 20 * math.log10(magnitude)


@dataclass(frozen=True)
class Summary:
    vswr1: float
    vswr2: float
    loss_db: float     # the worse of S21 and S12 (СТО ФРАК-002-2026 п. 13.1)
    fmax_hz: float


def summary(data: TwoPort) -> Summary:
    vswr1 = vswr2 = 1.0
    loss = -math.inf
    for index in range(len(data.frequencies)):
        vswr1 = max(vswr1, vswr(data.s11[index]))
        vswr2 = max(vswr2, vswr(data.s22[index]))
        magnitude = min(abs(data.s21[index]), abs(data.s12[index]))
        loss = max(loss, -20 * math.log10(magnitude) if magnitude > 0 else math.inf)
    return Summary(vswr1, vswr2, loss, data.frequencies[-1])
