"""«Допущен с отклонением» (owner 18.11 / 01.12.2026): the owner's recorded decision to use an СИ adapter up to a
frequency where its measured VSWR exceeds its own norm by a small margin.

The measurement and its verdict stay as measured; the concession only moves the applicability («Применять до») to its
`fmax_ghz` while the measurement it rests on is the card's current one. Pure: the bound, the values the label quotes
and the texts. Storage and the journal live in `instrument_concession_infrastructure` / the workflow.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from .domain import ProductionValidationError
from .instrument_norms import Norm, ghz_text, loss_db, transfer_points

# Owner 01.12.2026: «закрыть глаза на небольшие отклонения» — at most +0,10 VSWR over the item's norm at any point
# inside the admitted range. Loss gets no margin: it must stay within its own norm.
VSWR_MARGIN = 0.10
TOLERANCE_GHZ = 0.005


def _ceil(value: float, digits: int) -> str:
    step = Decimal(1).scaleb(-digits)
    return str(Decimal(str(value)).quantize(step, rounding=ROUND_CEILING)).replace(".", ",")


def _ghz(value: float) -> str:
    return format(round(value, 3), "g").replace(".", ",")


@dataclass(frozen=True)
class Concession:
    """What the label, the card and the passport quote: the admitted range and the measured worst values within it."""
    fmax_ghz: float
    worst_vswr: float
    worst_vswr_ghz: float
    max_loss_db: float
    max_loss_ghz: float
    granted_at: datetime | None = None
    granted_by: str = ""
    id: UUID | None = None
    file_id: UUID | None = None

    @property
    def vswr_text(self) -> str:
        text = _ceil(self.worst_vswr, 3)
        return text.rstrip("0") if text[-1] == "0" and not text.endswith(",00") else text

    @property
    def loss_text(self) -> str:
        return _ceil(max(self.max_loss_db, 0.0), 2)

    @property
    def line(self) -> str:
        """The card and the passport: «Допущен к применению до 12 ГГц · КСВН ≤ 1,141 (на 7,16 ГГц) · потери ≤ 0,09 дБ
        (на 6,66 ГГц)». Who and when stay in the journal (owner 01.12)."""
        return (f"Допущен к применению до {_ghz(self.fmax_ghz)} ГГц · КСВН ≤ {self.vswr_text} "
                f"(на {ghz_text(self.worst_vswr_ghz)} ГГц) · потери ≤ {self.loss_text} дБ "
                f"(на {ghz_text(self.max_loss_ghz)} ГГц)")

    @property
    def label_line(self) -> str:
        """The label's bottom line (owner 01.12): «Допущен до 12 ГГц · КСВН ≤ 1,141 · ≤ 0,09 дБ» — the widest text the
        58 mm line holds without an ellipsis; the grid above it gives the bands, the card and passport the full line."""
        return f"Допущен до {_ghz(self.fmax_ghz)} ГГц · КСВН ≤ {self.vswr_text} · ≤ {self.loss_text} дБ"


@dataclass(frozen=True)
class Bound:
    """The worst points inside `fmax_ghz` over every connection of the control, and whether the bound admits them."""
    fmax_ghz: float
    worst_vswr: float
    worst_vswr_ghz: float
    norm_at_worst: float | None
    excess: float              # the largest VSWR − norm inside the range (≤ 0: within the norm everywhere)
    excess_ghz: float
    excess_value: float
    excess_norm: float
    max_loss_db: float
    max_loss_ghz: float
    refusal: str = ""

    @property
    def allowed(self) -> bool:
        return not self.refusal

    def concession(self) -> Concession:
        return Concession(self.fmax_ghz, self.worst_vswr, self.worst_vswr_ghz, self.max_loss_db, self.max_loss_ghz)


def _num(value: float, digits: int = 3) -> str:
    return f"{value:.{digits}f}".rstrip("0").rstrip(".").replace(".", ",")


def bound(measurements, norm: Norm | None, fmax_ghz: float, *, top_ghz: float, applicable_ghz: float | None) -> Bound:
    """Check `fmax_ghz` against the measured points of every connection (`measurements`, the same control).

    Points above `fmax_ghz` are ignored: the item is used only up to it. Raises for an input that cannot be judged at
    all; returns a refused `Bound` (with the reason naming the frequency and value) when a point breaks the bound."""
    if norm is None:
        raise ProductionValidationError("Норма СИ не назначена — допуск с отклонением не к чему применять")
    if not measurements:
        raise ProductionValidationError("Нет замера в карточке СИ — допуск ставится на записанный замер")
    if not (fmax_ghz > 0):
        raise ProductionValidationError("Частота допуска должна быть больше 0 ГГц")
    top = min(top_ghz, norm.to_ghz)
    if fmax_ghz > top + TOLERANCE_GHZ:
        raise ProductionValidationError(f"Допустить можно не выше {_ghz(top)} ГГц — выше нет замера или нормы")
    if applicable_ghz is not None and fmax_ghz <= applicable_ghz + TOLERANCE_GHZ:
        raise ProductionValidationError(f"Замер и так соответствует норме до {_ghz(applicable_ghz)} ГГц — допуск не нужен")
    edge = fmax_ghz + TOLERANCE_GHZ
    worst = (0.0, 0.0, None)
    seen = False
    excess = (-1e9, 0.0, 0.0, 0.0)
    loss = (0.0, 0.0)
    loss_refusal = ""
    for measured in measurements:
        first, second = measured.points("S11"), measured.points("S22")
        for (f, left), (g, right) in zip(first, second):
            ghz = f / 1e9
            if f != g or ghz > edge:
                continue
            value = max(left, right)
            seen = True
            limit = norm.limit(ghz)
            if value > worst[0]:
                worst = (value, ghz, limit)
            if limit is not None and value - limit > excess[0]:
                excess = (value - limit, ghz, value, limit)
        for f, magnitude in transfer_points(measured):
            ghz = f / 1e9
            if ghz > edge:
                continue
            value = loss_db(magnitude)
            if value > loss[0]:
                loss = (value, ghz)
            limit = norm.loss.limit(ghz) if norm.loss else None
            if limit is not None and value > limit + 1e-12 and not loss_refusal:
                loss_refusal = (f"На {ghz_text(ghz)} ГГц потери {_num(value)} дБ при норме ≤ {_num(limit)} дБ — "
                                "по потерям допуск с отклонением не даётся")
    if not seen:
        raise ProductionValidationError(f"До {_ghz(fmax_ghz)} ГГц в замере нет измеренных точек — допускать нечего")
    refusal = ""
    if excess[0] > VSWR_MARGIN + 1e-9:
        refusal = (f"На {ghz_text(excess[1])} ГГц КСВН {_num(excess[2])} при норме ≤ {_num(excess[3])} — превышение "
                   f"{_num(excess[0])}, допускается не больше +{_num(VSWR_MARGIN, 2)}")
    elif loss_refusal:
        refusal = loss_refusal
    return Bound(fmax_ghz, worst[0], worst[1], worst[2], excess[0], excess[1], excess[2], excess[3], loss[0], loss[1],
                 refusal)
