"""The VNA's control adapter and its reference curve (СТО ФРАК-002-2026, разд. 14): the rules the database cannot see.

A control adapter is an appointment, not a role of its card: norms, labels, passports and the planner read role «adapter»
and keep working. One VNA has one appointment in force, an appointment one curve in force; both are closed, never deleted.
That much the database holds itself, and that a curve is the appointed adapter's own and rests on this VNA's passed kit
check (0270_vna_control_standard). Here: which card may be appointed, when a new curve may be taken and at which
connectors it applies. Pure; the rows live in `vna_control_infrastructure`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.shared.clock import as_utc
from .matings import resource_problem
from .rf_interfaces import RfDetails
from .traceability import InstrumentStatus
from .vna_checks import due_after

# `control_only` — the adapter is never a link of the stand; `shared` — it is one too, until a second piece is bought.
STAND_USES = ("control_only", "shared")
REASON_MAX = 500
FIRST_CURVE = "первая эталонная кривая этого назначения"   # the reason of a curve that replaces nothing
FEMALE_35 = ("3.5mm", "розетка", "гнездо")
KEPT_CALIBRATION = "kept_calibration"   # the mark in a session's snapshot; #1587, part 2, settles its name — set it here


def is_control_shape(rf: RfDetails) -> bool:
    """3,5 мм розетка – розетка. A permanent port adapter is вилка – розетка (`vna_port_adapters`): never this shape."""
    return rf.role == "adapter" and [(p.series, p.body, p.center) for p in rf.interfaces] == [FEMALE_35, FEMALE_35]


def eligibility_problems(rf: RfDetails, *, quantity: int, serial_number: str, status: str, used: int,
                         resource: int | None) -> tuple[str, ...]:
    """Why this card may not be the control adapter, every reason at once; () — it may. `used`, `resource` — its matings
    and their limit (`MatingRepository.usage`), judged by the one rule of the bench."""
    problems = []
    if not is_control_shape(rf):
        problems.append("не переход 3,5 мм розетка – розетка")
    if not rf.confirmed:
        problems.append("разъёмы в карточке не подтверждены")
    if quantity != 1:
        problems.append(f"в карточке {quantity} шт — нужен один экземпляр")
    if not serial_number.strip():
        problems.append("нет зав. №")
    if status != InstrumentStatus.ACTIVE.value:
        problems.append(f"статус «{status}»")
    if worn := resource_problem(used, resource):
        problems.append(worn)
    return tuple(problems)


def kit_check_problem(kit: tuple[datetime, bool] | None, weekly: tuple[datetime, bool] | None, now: datetime) -> str:
    """Why no new reference curve may be taken after these last monthly (`kit`) and weekly checks of the VNA, each
    (performed at, passed); '' — it may.

    The 6650F27 measures are the only independent proof that the VNA is right that day. Without it a drifted VNA would
    become its own reference, and a failed weekly check would be «fixed» by taking the curve again."""
    if kit is None:
        return "ежемесячная проверка ВАЦ мерами 6650F27 ещё не проводилась"
    performed_at, passed = as_utc(kit[0]), kit[1]
    if not passed:
        return "последняя ежемесячная проверка ВАЦ мерами 6650F27 не пройдена"
    if as_utc(now) > due_after("kit_standards", performed_at):
        return "ежемесячная проверка ВАЦ мерами 6650F27 просрочена"
    if weekly is not None and not weekly[1] and performed_at <= as_utc(weekly[0]):
        return "после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27"
    return ""


def calibration_problem(snapshot: Mapping, calibrated_at: datetime | None, opened_at: datetime) -> str:
    """Why no new reference curve may be taken on the calibration a session has now; '' — it may.

    СТО ФРАК-002-2026 изм. 3, 14.3.2: it is made in the same session. A session that goes on under a calibration ERP kept
    from an earlier one (#1587, part 2) may measure, but not take the curve. Its mark says so, and so does a calibration
    older than the session, whatever the mark is called."""
    own = calibrated_at is not None and not snapshot.get(KEPT_CALIBRATION) and as_utc(calibrated_at) >= as_utc(opened_at)
    return "" if own else "нужна калибровка АКМ, выполненная в этом же сеансе, — откалибруйте АКМ заново"


@dataclass(frozen=True)
class Plane:
    """The calibration plane of one port: its connector (`RfInterface.label`) and the card it belongs to — a permanent
    port adapter or the cable itself."""
    connector: str
    card_id: UUID


def _shown(connector: str) -> str:
    return connector.replace("3.5mm", "3,5 мм")


def planes_problem(taken: Sequence[Plane], current: Sequence[Plane]) -> str:
    """Why a curve does not apply at the planes of ports 1 and 2; '' — it does. The connectors decide: another cable or
    port adapter with the same connector keeps the curve."""
    return "; ".join(f"порт {port}: кривая снята на {_shown(then.connector)}, сейчас {_shown(now.connector)}"
                     for port, (then, now) in enumerate(zip(taken, current, strict=True), start=1)
                     if then.connector != now.connector)
