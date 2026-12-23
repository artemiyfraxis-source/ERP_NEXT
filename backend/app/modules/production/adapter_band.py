"""One rule for a stand adapter's band (СТО ФРАК-002-2026 п. 12.5.2–12.5.3, изм. 1): is it corrected by its own file
over the measurement band, and — when it stays in the КБ uncorrected — do its file and its assigned norm together
bound its |Γ| over the WHOLE band. The VNA bench (`vna_bench_api._judge_adapter`) and the КБ measurement plan
(`vna_planner`) both decide through it, so the plan refuses exactly where the bench would.

A pooled registry card (quantity > 1) has no piece the file could belong to (the registry binds files to a card,
never to one of its pieces): its file neither corrects nor bounds the adapter."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .instrument_norms import Norm
from .vna_dsp import HOLD_FLOOR_HZ, HOLD_START_MAX_HZ

TOLERANCE_HZ = 1.0


def frequency_text(hz: float) -> str:
    """«1 МГц», «0,5 ГГц»: below 100 МГц in МГц, otherwise in ГГц (three decimals at most, decimal comma)."""
    value, unit = (hz / 1e6, "МГц") if hz < 100e6 else (hz / 1e9, "ГГц")
    return f"{f'{value:.3f}'.rstrip('0').rstrip('.').replace('.', ',')} {unit}"


def band_text(low_hz: float, high_hz: float) -> str:
    """«1 МГц–0,5 ГГц», «0,5–18 ГГц»: one unit is written once."""
    low, high = frequency_text(low_hz), frequency_text(high_hz)
    if low_hz <= 0 or low.split()[1] == high.split()[1]:
        return f"{low.split()[0]}–{high}"
    return f"{low}–{high}"


def pooled_file_text(quantity: int) -> str:
    """Why a pooled card's file is not the piece's own characterization."""
    return (f"карточка на {quantity} шт.: файл характеристики не привязан к экземпляру — замер без поправки или "
            "привяжите файл к экземпляру (заведите экземпляр отдельной карточкой)")


def file_corrects(file_hz: tuple[float, float] | None, band_hz: tuple[float, float], quantity: int = 1) -> bool:
    """The file can correct the adapter on the session points of the band (`vna_dsp.resample`: no point above the
    file's last one; below its first one only the hold from ≤ 10 МГц down to 1 МГц). A pooled card's file never does."""
    if file_hz is None or quantity > 1:
        return False
    (first, last), (low, high) = file_hz, band_hz
    if high > last + max(TOLERANCE_HZ, last * 1e-9):
        return False
    return low >= first - TOLERANCE_HZ or (first <= HOLD_START_MAX_HZ + TOLERANCE_HZ and low >= HOLD_FLOOR_HZ - TOLERANCE_HZ)


def band_points(grid: Sequence[float], band_hz: tuple[float, float]) -> tuple[float, ...]:
    """The points of a sweep an item is judged by: those inside its band."""
    return tuple(f for f in grid if band_hz[0] - TOLERANCE_HZ <= f <= band_hz[1] + TOLERANCE_HZ)


def correction_ways(grid: Sequence[float], band_hz: tuple[float, float]) -> list[tuple[float, ...]]:
    """The points a КБ may be corrected on, the better choice first: the whole sweep of the session, the points inside the band
    of the КБ — the only ones judged. A band with one point of the grid (a customer's 1570–1580 МГц) is not a way: the file of
    the result would hold that one, and a measurement has two at least."""
    inside = band_points(grid, band_hz)
    return [tuple(grid), *([inside] if 2 <= len(inside) < len(grid) else [])]


def correction_sweeps(file_hz: tuple[float, float] | None, grid: Sequence[float], band_hz: tuple[float, float],
                      quantity: int = 1) -> list[tuple[float, ...]]:
    """The ways (`correction_ways`) whose every point the file reaches; none — a file is never continued. The bench corrects by
    the first that serves, the plan counts on a correction when there is one: the last point of the sweep inside a band to
    11 ГГц is 10 998,389 МГц, and that is what both ask the file for."""
    return [points for points in correction_ways(grid, band_hz) if file_corrects(file_hz, (points[0], points[-1]), quantity)]


@dataclass(frozen=True)
class AdapterBand:
    """`covered` — corrected, or uncorrected with its file and norm bounding |Γ| over the whole band; otherwise refused
    with the first uncovered stretch (`gap_hz`, `first_gap_hz` — the first band point inside it) and the reason."""
    covered: bool
    source: str = ""                               # covered: «поправка», «файл», «норма» or «файл и норма»
    gap_hz: tuple[float, float] | None = None
    first_gap_hz: float | None = None
    text: str = ""                                 # refused: the reason, without the adapter's name

    @property
    def gap_text(self) -> str:
        return band_text(*self.gap_hz) if self.gap_hz else ""


def _uncovered(low: float, high: float, spans) -> list[tuple[float, float]]:
    """[low, high] minus the spans (each already widened by the tolerance)."""
    pieces, start = [], low
    for a, b in sorted(spans):
        if b < start:
            continue
        if a > start:
            pieces.append((start, min(a, high)))
        start = max(start, b)
        if start >= high:
            break
    if start < high:
        pieces.append((start, high))
    return [(a, b) for a, b in pieces if b > a]


def adapter_band(band_hz: tuple[float, float], *, file_hz: tuple[float, float] | None = None, norm: Norm | None = None,
                 quantity: int = 1, corrected: bool = False, points=None, file_problem: str = "") -> AdapterBand:
    """The adapter over the band `band_hz` (Hz). `file_hz` — the span of its newest «Замер ВАЦ» file, `norm` — its
    assigned norm, `quantity` — of its registry card, `corrected` — the bench removes it by that file (then nothing
    else is asked). `points` — the session grid: the bench judges only the points it sweeps; without them (the plan)
    the band is judged as a whole. `file_problem` — why the file does not correct it (`adapter_file_problem`), named in
    the reason."""
    if corrected:
        return AdapterBand(True, "поправка")
    low, high = band_hz
    own = file_hz if quantity <= 1 else None
    spans = []
    if own is not None:
        spans.append((own[0] - TOLERANCE_HZ, own[1] + TOLERANCE_HZ))
    if norm is not None:
        spans.append((norm.from_ghz * 1e9 - TOLERANCE_HZ, norm.to_ghz * 1e9 + TOLERANCE_HZ))
    holes = _uncovered(low, high, spans)
    if points is not None:
        # The bench sweeps only its points: the first one neither the file nor the norm reaches (review #1140).
        first = next((f for f in points if low - TOLERANCE_HZ <= f <= high + TOLERANCE_HZ
                      and not (own is not None and own[0] - TOLERANCE_HZ <= f <= own[1] + TOLERANCE_HZ)
                      and (norm is None or norm.limit(f / 1e9) is None)), None)
        gap = (next((h for h in holes if h[0] - TOLERANCE_HZ <= first <= h[1] + TOLERANCE_HZ), (first, first))
               if first is not None else None)
    else:
        gap = holes[0] if holes else None
        first = gap[0] if gap else None
    if gap is None:
        file_whole = own is not None and own[0] - TOLERANCE_HZ <= low and own[1] + TOLERANCE_HZ >= high
        norm_whole = norm is not None and norm.from_ghz * 1e9 - TOLERANCE_HZ <= low and norm.to_ghz * 1e9 + TOLERANCE_HZ >= high
        return AdapterBand(True, "файл" if file_whole else "норма" if norm_whole else "файл и норма")
    if own is not None:
        file_part = f"файл замера — {band_text(*own)}" + (f" (без поправки: {file_problem})" if file_problem else "")
    elif file_hz is not None:
        file_part = f"файл карточки на {quantity} шт. не привязан к экземпляру"
    else:
        file_part = "файла замера нет"
    norm_part = f"норма {norm.reference} — {band_text(norm.from_ghz * 1e9, norm.to_ghz * 1e9)}" if norm else "норма не назначена"
    text = (f"ни файл, ни норма не покрывают полосу изделия {band_text(low, high)}: {file_part}, {norm_part}; "
            f"не покрыто {band_text(*gap)} — вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО п. 12.5.2)")
    return AdapterBand(False, gap_hz=gap, first_gap_hz=first, text=text)
