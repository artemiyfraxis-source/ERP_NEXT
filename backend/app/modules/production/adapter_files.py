"""Whether a stand adapter's newest «Замер ВАЦ» file still holds (СТО ФРАК-002-2026 ред. 3 п. 12.5.2, 15.3, 13.1): the
VNA bench before correcting by it and the КБ measurement plan before counting on that correction ask the same."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from datetime import date
from uuid import UUID

from sqlalchemy import func, select

from .instrument_characterization import STEP_TOLERANCE_GHZ, application, characterization
from .instrument_concession_infrastructure import concession_for
from .instrument_control import RECHECK_MATINGS, control_since, next_control_date
from .instrument_norms import loss_uncertainty_for, norm_for, uncertainty_for
from .mating_infrastructure import InstrumentMatingRow
from .vna_screens import number_text


def _band_tolerance(end_hz: float, points: Sequence[float], top_hz: float) -> float:
    """How far above its applicability (ГГц) an adapter still serves. The shop's grid (1 МГц – 18 ГГц, 2001 points) has no
    point at 11 or 4 ГГц: the file of a TNC adapter ends at 10,9984, the item goes to 11. The label and the passport call
    that «до 11 ГГц» by STEP_TOLERANCE_GHZ, and so does the bench — when the file (its last point `end_hz`) reaches every
    point the session sweeps within the band. A finer grid with a point above it, or no grid (`points` empty): none."""
    last = points[bisect_right(points, top_hz + 1.0) - 1] if points else None
    return STEP_TOLERANCE_GHZ if last is not None and last <= end_hz + max(1.0, end_hz * 1e-9) else 1e-9


def adapter_file_problem(uow, card, rf, file_id: UUID, today: date, top_hz: float | None, model: str,
                         points: Sequence[float] = ()) -> str:
    """СТО ред. 3 п. 12.5.2: the adapter's file holds while its next control (15.3: 12 calendar months or 100 matings,
    `instrument_control` — the same date as on the card and label) has not come and the item's band is within the
    adapter's applicability by 13.1 (`_band_tolerance`; `points` — the frequencies of the session's sweep). '' — the file
    holds."""
    measured = characterization(uow.instrument_files.get(card.id, file_id))
    if measured is None:
        return f"файл перехода {card.inventory_number} не читается как замер ВАЦ"
    when = measured.measured_on
    due = next_control_date(when)
    if due is not None and due < today:
        return (f"замер перехода {card.inventory_number} от {when:%d.%m.%Y} старше 12 мес. (контроль до "
                f"{due:%d.%m.%Y}) — следующий контроль (СТО 15.3)")
    since = control_since(when)
    matings = uow.session.execute(select(InstrumentMatingRow.side, func.sum(InstrumentMatingRow.delta)).where(
        InstrumentMatingRow.instrument_id == card.id, InstrumentMatingRow.created_at >= since)
        .group_by(InstrumentMatingRow.side)).all()
    used = max((int(total or 0) for _, total in matings), default=0)
    if used >= RECHECK_MATINGS:
        return (f"после замера перехода {card.inventory_number} от {when:%d.%m.%Y} — {used} сочленений, контроль — каждые "
                f"{RECHECK_MATINGS} (СТО 15.3)")
    if top_hz is not None:
        judged = application(measured, tuple(p.series for p in rf.interfaces), norm_for(card.name, card.doc_designation or "", rf),
                             uncertainty=uncertainty_for(model, measured), loss_uncertainty=loss_uncertainty_for(model))
        fit = judged.fit_ghz
        concession = concession_for(uow.session, card.id, file_id)  # owner's «допущен до N ГГц» extends the usable band
        if concession is not None and concession.fmax_ghz > (fit or 0.0):
            fit = concession.fmax_ghz
        if not fit:
            return f"применимость перехода {card.inventory_number} не установлена (нет нормы или не соответствует, СТО 13.1)"
        top = top_hz / 1e9
        if top > fit + _band_tolerance(measured.points("S11")[-1][0], points, top_hz):
            digits = 2 if number_text(fit, 2) != number_text(top, 2) else 4   # never «до 11 ГГц, а полоса — до 11 ГГц»
            return (f"переход {card.inventory_number} пригоден до {number_text(fit, digits)} ГГц, а полоса изделия — до "
                    f"{number_text(top, digits)} ГГц (СТО 12.5.3)")
    return ""
