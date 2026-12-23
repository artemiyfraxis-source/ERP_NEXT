"""The VNA's control adapter and its reference curve (СТО ФРАК-002-2026, разд. 14): the rules the database cannot see.

A control adapter is an appointment, not a role of its card: norms, labels, passports and the planner read role «adapter»
and keep working. One VNA has one appointment in force, an appointment one curve in force; both are closed, never deleted.
That much the database holds itself, and that a curve is the appointed adapter's own and rests on this VNA's passed kit
check (0274_vna_control_standard). Here: which card may be appointed, when a new curve may be taken and at which
connectors it applies. Pure; the rows live in `vna_control_infrastructure`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.shared.clock import as_utc
from .domain import ProductionValidationError
from .matings import resource_problem
from .rf_interfaces import RfDetails
from .traceability import InstrumentStatus
from .vna_checks import due_after

# `control_only` — the adapter is never a link of the stand; `shared` — it is one too, until a second piece is bought.
STAND_USES = ("control_only", "shared")
VNA_APP = "S2VNA"   # «Программа ВАЦ» of the card: the checks of разд. 14 run on this VNA only (Arinst VL — not commissioned)
REASON_MIN, REASON_MAX = 10, 500
FIRST_CURVE = "первая эталонная кривая этого назначения"   # the reason of a curve that replaces nothing
OTHER_SESSION = "нужна калибровка АКМ, выполненная в этом же сеансе, — откалибруйте АКМ заново"   # 14.3.2
FEMALE_35 = ("3.5mm", "розетка", "гнездо")


def decision_reason(value: str) -> str:
    """The reason of a superadministrator's decision about the checks of a VNA, as it is kept: one line, never a formality."""
    reason = " ".join(value.split())
    if not REASON_MIN <= len(reason) <= REASON_MAX:
        raise ProductionValidationError(f"Укажите причину — от {REASON_MIN} до {REASON_MAX} знаков")
    return reason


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


def kit_check_problem(kit: tuple[datetime, bool] | None, weekly: tuple[datetime, bool] | None, now: datetime,
                      measured_at: datetime | None = None) -> str:
    """Why no new reference curve may be taken after these last monthly (`kit`) and weekly checks of the VNA, each
    (performed at, passed); '' — it may. `measured_at` — when its first connection was made, None — it is to be made now.

    The 6650F27 measures are the only independent proof that the VNA is right that day. Without it a drifted VNA would
    become its own reference, and a failed weekly check would be «fixed» by taking the curve again. So after a failure the
    order is 14.3.1's: the measures, then the curve — one measured before them may be of the VNA that failed."""
    if kit is None:
        return "ежемесячная проверка ВАЦ мерами 6650F27 ещё не проводилась"
    performed_at, passed = as_utc(kit[0]), kit[1]
    if not passed:
        return "последняя ежемесячная проверка ВАЦ мерами 6650F27 не пройдена"
    if as_utc(now) > due_after("kit_standards", performed_at):
        return "ежемесячная проверка ВАЦ мерами 6650F27 просрочена"
    if weekly is not None and not weekly[1]:
        if performed_at <= as_utc(weekly[0]):
            return "после непройденной еженедельной проверки ВАЦ ещё не проверен мерами 6650F27"
        if measured_at is not None and as_utc(measured_at) < performed_at:
            return "её сняли раньше, чем проверили ВАЦ мерами 6650F27 после непройденной еженедельной, — снимите заново"
    return ""


@dataclass(frozen=True)
class Plane:
    """The calibration plane of one port: its connector (`RfInterface.label`) and the card it belongs to — a permanent
    port adapter or the cable itself."""
    connector: str
    card_id: UUID


def shown(connector: str) -> str:
    """A connector as people write it: «3,5 мм вилка, штырь»."""
    return connector.replace("3.5mm", "3,5 мм")


def planes_problem(taken: Sequence[Plane], current: Sequence[Plane]) -> str:
    """Why a curve does not apply at the planes of ports 1 and 2; '' — it does. The connectors decide: another cable or
    port adapter with the same connector keeps the curve."""
    return "; ".join(f"порт {port}: кривая снята на {shown(then.connector)}, сейчас {shown(now.connector)}"
                     for port, (then, now) in enumerate(zip(taken, current, strict=True), start=1)
                     if then.connector != now.connector)
