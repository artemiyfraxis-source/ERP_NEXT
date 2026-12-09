"""Which pieces of a closed ОБ.019 cutting run are already handed in (review of #1296, 09.12.2026).

A run counts pieces of one cut length; КБ of that length hand them in one by one («Готово по КБ»). Accounted per length
as a pool, oldest run first: every hand-in of a КБ of the length takes its pieces ((good + defects) × wires per ПФ) from
the runs started before it (09.12.2026: also while the run is still open — its count at «Завершить» holds those
pieces). A run stays offered to the hand-in while some of its pieces are left, and its count may be corrected down to
what was already taken from it. Before, any hand-in of the length took the whole run: with two
КБ of 180 мм and a run of 30, handing in КБ1 (20) dropped the 10 pieces left for КБ2."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.modules.production import machine_runs as runs
from app.modules.production import machine_writes as commands
from app.modules.production import machines as rules
from app.modules.production.cutting_infrastructure import CuttingMemberRow
from app.modules.production.infrastructure import ProductionOutputRow


@dataclass
class RunLeft:
    row: commands.MachineWriteRow
    length: str
    moment: datetime
    count: int | None
    started: datetime  # the run's start: its transfer write
    planned: int | None = None  # the run's «Тираж»: what a run without a count may take at most
    taken: Decimal = Decimal(0)
    # A run of unknown count with a hand-in of its length after it: taken as a whole (its pieces are not known).
    handed: bool = False

    @property
    def left(self) -> Decimal | None:
        if self.count is None:
            return None
        return max(Decimal(0), Decimal(self.count) - self.taken)

    @property
    def offered(self) -> bool:
        return not self.handed if self.count is None else self.left > 0


def hand_ins(session, group_id) -> dict[str, list[tuple[datetime, Decimal]]]:
    """Pieces handed in per cut length of the group, in time order: [(moment, pieces)]."""
    group_id = group_id if isinstance(group_id, UUID) else UUID(str(group_id))  # a run's payload keeps it as text
    per_unit: dict[UUID, tuple[str, Decimal]] = {}
    for member in session.scalars(select(CuttingMemberRow).where(CuttingMemberRow.group_id == group_id)):
        units = Decimal(member.assembly_quantity or 0)
        wires = Decimal(member.blank_quantity) / units if units > 0 and member.blank_quantity else Decimal(1)
        per_unit[member.operation_id] = (runs.length_key((member.row_snapshot or {}).get("cut_length_mm")), wires)
    result: dict[str, list[tuple[datetime, Decimal]]] = {}
    if not per_unit:
        return result
    for output in session.scalars(select(ProductionOutputRow).where(ProductionOutputRow.operation_id.in_(list(per_unit)))
                                  .order_by(ProductionOutputRow.finished_at)):
        length, wires = per_unit[output.operation_id]
        pieces = (Decimal(output.good_quantity) + Decimal(output.defect_quantity)) * wires
        result.setdefault(length, []).append((runs.aware(output.finished_at), pieces))
    return result


def _planned(value) -> int | None:
    try:
        return int(value) if value is not None and int(value) > 0 else None
    except (TypeError, ValueError):
        return None


def run_moment(run: dict) -> str:
    """A run frozen with a count had its pieces fixed when it froze: a hand-in after that took them, even if «Завершить»
    closes the run later. Frozen without a count, its pieces became known only at «Завершить»."""
    known_at_close = run.get("frozen_count") is None and run.get("closed_at")
    return run["closed_at"] if known_at_close else run.get("frozen_at") or run["closed_at"]


def group_runs(session, group_id) -> list[RunLeft]:
    """Closed (not live) runs of the group on any linked machine, newest first, with what the hand-ins took of each."""
    links = [link.equipment_id for link in session.scalars(select(rules.MachineLinkRow))]
    found: list[RunLeft] = []
    for row in session.scalars(select(commands.MachineWriteRow).where(
            commands.MachineWriteRow.equipment_id.in_(links), commands.MachineWriteRow.purpose == "transfer",
            runs.group_of_run() == str(group_id)).order_by(commands.MachineWriteRow.created_at.desc())):
        run = runs.info(row)
        if run is None or run.get("group_id") != str(group_id):
            continue
        # The same count as the job's «сделано» in the card's queue (machine_runs.job_count); a run still counting live
        # (open, or a lost re-send not frozen) is handed in after «Завершить».
        counted = runs.job_count(session, row, {}, False)
        if counted is None or counted["live"]:
            continue
        found.append(RunLeft(row, runs.length_key(run["length_mm"]), datetime.fromisoformat(run_moment(run)),
                             counted["count"], runs.aware(row.created_at), _planned(run.get("quantity"))))
    handed = hand_ins(session, group_id)
    for length in {item.length for item in found}:
        pool = sorted((item for item in found if item.length == length), key=lambda item: item.moment)
        for moment, pieces in handed.get(length, []):
            for item in pool:
                # A hand-in takes from a run started before it, even one still open then: the run's count holds those
                # pieces too (cut 20, hand in КБ1 = 20, cut 10 more, close with 30 → 10 left for КБ2, 09.12.2026).
                if item.started > moment or pieces <= 0:
                    continue
                if item.count is None:
                    # Its pieces are not known: it takes the hand-in up to its «Тираж» (all of it without one), the rest
                    # goes on to the counted runs — never more than the run could have cut (09.12.2026).
                    room = None if item.planned is None else max(Decimal(0), Decimal(item.planned) - item.taken)
                    if item.handed and (room is None or room <= 0):
                        continue
                    take = pieces if room is None else min(room, pieces)
                    item.handed = True
                    item.taken += take
                    pieces -= take
                    continue
                take = min(item.left, pieces)
                item.taken += take
                pieces -= take
    return found
