"""Что ОТК сказал про изделия КБ — один читатель фактов ОТК для готовой продукции (владелец 23.12.2026).

Акт приёмки ГП ставит «выпущено» сам кладовщик (`finished_goods.allocate_production_act`): это не решение ОТК. Решения ОТК
живут у изделий заданий (`production_serials`, попытки `production_qc_reviews`), здесь они свёрнуты по КБ. Только чтение и
только справка: ничего не запрещает. КБ без изделий в ERP в ответе нет — её проверяют вне ERP, это не «нет решения».
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import ProductionQcReviewRow, ProductionSerialRow, ProductionTaskRow
from app.modules.production.plan import kit_stage_key, normalize_project_number
from app.modules.production.qc_items import ReviewState
from app.modules.production.traceability import DefectDisposition, SerialStatus, otk_accepted_status


@dataclass(frozen=True)
class OtkFacts:
    """Изделия КБ (штуки) по последнему слову ОТК; `undecided` — решения нет. `cancelled` — изделия отменённых заданий:
    в решения не входят, но сделанные до отмены могут лежать на складе."""
    accepted: int = 0
    rework: int = 0
    rejected: int = 0
    undecided: int = 0
    cancelled: int = 0

    @property
    def pieces(self) -> int:
        return self.accepted + self.rework + self.rejected + self.undecided

    def excess(self, taken: Decimal, made: Decimal) -> Decimal:
        """На сколько принятое складом от цеха (`taken`) больше годных: столько штук на доработке или в браке точно среди
        принятого; 0 — не доказано. `made` — сделано или делается по заданиям (штуки могут быть и без номеров). Принято
        больше, чем изделий с номерами, — часть сделана мимо них, сколько именно, ERP не знает: счёт ничего не доказывает.
        Так же и с изделиями отменённых заданий: принятое могло быть из них."""
        defective = self.rework + self.rejected
        if not defective or self.cancelled or taken > self.pieces:
            return Decimal(0)
        return max(taken - (max(made, Decimal(self.pieces)) - defective), Decimal(0))

    def outside(self, taken: Decimal, made: Decimal) -> Decimal:
        """Сколько принятых штук точно сделано вне заданий ERP: их больше, чем заданий и изделий с номерами,
        отменённые задания включены."""
        return max(taken - max(made, Decimal(self.pieces)) - self.cancelled, Decimal(0))


def otk_verdict(status: str, in_box: bool, review_state: str | None, disposition: str | None) -> str:
    """accepted | rework | rejected | undecided одного изделия: его статус и последняя попытка ОТК. «Доработка» — не
    списание: изделие вернётся."""
    if review_state == ReviewState.REJECTED.value and disposition == DefectDisposition.USE_AS_IS.value:
        return "accepted"
    if status == SerialStatus.REWORK.value:
        return "rework"
    if status == SerialStatus.DEFECT.value:
        return "rejected"
    if otk_accepted_status(status, in_box) or review_state == ReviewState.ACCEPTED.value:
        return "accepted"
    return "undecided"


def read_otk_facts(session: Session, projects: Collection[str]) -> dict[str, OtkFacts]:
    """`kit_stage_key` КБ → факты ОТК по заданиям проектов `projects` (№ в каноне); изделия отменённых — отдельным числом.
    Два запроса на весь список, счёт — в базе и только по этим проектам; КБ без изделий живых заданий в словаре нет."""
    task, serial, review = ProductionTaskRow, ProductionSerialRow, ProductionQcReviewRow
    names = [name for name in session.scalars(select(task.project).distinct())
             if normalize_project_number(name) in projects]
    if not names:
        return {}
    last = (
        select(review.serial_id, func.max(review.attempt).label("attempt"))
        .join(serial, serial.id == review.serial_id).join(task, task.id == serial.task_id)
        .where(task.project.in_(names)).group_by(review.serial_id).subquery()
    )
    fields = (task.project, task.item, task.status, serial.status, serial.current_box_id.is_not(None), review.state, review.disposition)
    rows = session.execute(
        select(*fields, func.count())
        .select_from(serial)
        .join(task, task.id == serial.task_id)
        .outerjoin(last, last.c.serial_id == serial.id)
        .outerjoin(review, and_(review.serial_id == last.c.serial_id, review.attempt == last.c.attempt))
        .where(task.project.in_(names))
        .group_by(*fields)
    )
    counts: dict[str, dict[str, int]] = {}
    for project, item, task_status, status, in_box, state, disposition, pieces in rows:
        kb = counts.setdefault(kit_stage_key(project, item), {})
        verdict = ("cancelled" if task_status == ProductionStatus.CANCELLED.value
                   else otk_verdict(status, bool(in_box), state, disposition))
        kb[verdict] = kb.get(verdict, 0) + pieces
    return {key: OtkFacts(**kb) for key, kb in counts.items() if set(kb) != {"cancelled"}}
