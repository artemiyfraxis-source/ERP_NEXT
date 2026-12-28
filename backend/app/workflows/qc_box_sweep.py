"""Проверка открытых коробок ОТК (координатор 28.12.2026): раз в несколько минут воркер закрывает каждую полную коробку, все изделия
которой решены и годны к приёмке, каким бы путём она ни осталась открытой — замер без нормы затухания (сообщения `vswr_passed` нет),
ЭТК снова прочиталась, а решать и сдавать больше нечего, ещё не найденный случай.

Правило одно — `qc_items.finalize_task_boxes`: проверка сама ничего не принимает, не меряет, не печатает и не двигает. Каждое задание —
своей транзакцией, замок проекта — первым; занятое сейчас задание пропускается до следующего прохода. Закрывать нечего — ни одной записи.
Выключатель — `ERP_QC_BOX_SWEEP=0` в окружении воркера (по умолчанию включена)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
import logging
import os
import time
import traceback
from typing import Any
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased, sessionmaker

from app.modules.production.domain import FinishBasis, ProductionStatus
from app.modules.production.infrastructure import (
    ProductionBoxRow, ProductionQcInspectionRow, ProductionQcReviewRow, ProductionSerialRow, ProductionTaskRow,
    SqlAlchemyProductionUnitOfWork,
)
from app.modules.production.qc_items import FINAL_DISPOSITIONS, ReviewState, full_box_closing
from app.modules.production.traceability import BoxStatus, SerialStatus

from .otk_sample import etk_rule, read_task_etk_quietly

log = logging.getLogger(__name__)

ENV_FLAG = "ERP_QC_BOX_SWEEP"
CLOSED_BY_SWEEP = "закрыта проверкой"
TASKS_PER_RUN = 50
SECONDS_PER_RUN = 2.0   # цикл воркера общий: дольше проход других не держит, остальное — на следующем круге


def enabled() -> bool:
    return os.getenv(ENV_FLAG, "").strip() != "0"


@dataclass(frozen=True)
class SweepRun:
    """Итог прохода: закрыто коробок; с какого задания продолжать (None — обошли все); ошибки по заданиям (виды, без имён)."""
    closed: int = 0
    after: UUID | None = None
    errors: tuple[str, ...] = ()


def candidates(session: Session, after: UUID | None, limit: int) -> list[UUID]:
    """Задания, где коробка могла бы закрыться: решённых изделий без закрытой коробки не меньше, чем мест в самой маленькой сданной.
    Только отбор — закрывать ли, решает `finalize_task_boxes`. Отменённые и закрытые отгрузкой — не здесь."""
    review, newer, serial, box, task = (ProductionQcReviewRow, aliased(ProductionQcReviewRow), ProductionSerialRow, ProductionBoxRow,
                                        ProductionTaskRow)
    decided = select(serial.task_id.label("task_id"), func.count().label("pieces")).join(review, review.serial_id == serial.id).where(
        serial.current_box_id.is_(None), serial.status != SerialStatus.FINISHED_GOODS.value,
        or_(review.state == ReviewState.ACCEPTED.value, review.disposition.in_([item.value for item in FINAL_DISPOSITIONS])),
        ~select(newer.id).where(newer.serial_id == serial.id, newer.attempt > review.attempt).exists(),
    ).group_by(serial.task_id).subquery()
    available = box.quantity - box.consumed - box.reserved - box.rejected
    smallest = select(func.min(available)).where(
        box.task_id == decided.c.task_id, box.status.in_((BoxStatus.OPERATOR_CLOSED.value, BoxStatus.CONFIRMED.value)), available > 0,
        ~select(ProductionQcInspectionRow.id).where(ProductionQcInspectionRow.box_id == box.id).exists(),
    ).correlate(decided).scalar_subquery()
    query = select(task.id).join(decided, decided.c.task_id == task.id).where(
        task.status.in_((ProductionStatus.RUNNING.value, ProductionStatus.DONE.value)),
        or_(task.finish_basis.is_(None), task.finish_basis != FinishBasis.SHIPMENT.value), decided.c.pieces >= smallest)
    if after is not None:
        query = query.where(task.id > after)
    return list(session.scalars(query.order_by(task.id).limit(limit)))


# Задание → день, когда о нём уже сказали: проход каждые несколько минут, а в журнал — раз в сутки.
_told: dict[tuple[UUID, str], date] = {}


def _tell(task_id: UUID, what: str, now: datetime, error: Exception | None = None) -> None:
    """Без проекта, КБ и заказчика: id задания и вид причины; у ошибки — где она случилась. Текст ошибки не пишется: в нём бывают
    имена и значения из базы."""
    today = now.date()
    for key in [key for key, day in _told.items() if day != today]:
        del _told[key]
    if (task_id, what) not in _told:
        _told[(task_id, what)] = today
        log.log(logging.WARNING if error is None else logging.ERROR, "Проверка коробок ОТК: задание %s — %s; коробка остаётся открытой%s",
                task_id, what, "" if error is None else "\n" + "".join(traceback.format_tb(error.__traceback__)).rstrip())


def close_task(uow_factory: Callable[[], Any], techcards_factory, task_id: UUID, now: datetime) -> int:
    """Закрыть полные коробки одного задания; 0 — нечего, задание занято или уехало с завода."""
    from app.modules.production.api import shipped_task_ids

    with uow_factory() as uow:
        if not uow.production.try_lock(task_id):
            return 0
        task = uow.production.get(task_id)
        if task is None or task.status is ProductionStatus.CANCELLED or shipped_task_ids(uow, (task,)):
            return 0
        read = read_task_etk_quietly(techcards_factory, task)
        close = full_box_closing(uow, task, lambda: etk_rule(read, uow, task))
        closed = close(now, CLOSED_BY_SWEEP) if close is not None else []
        if closed:
            uow.commit()
        elif read.unread:
            _tell(task_id, f"ЭТК не прочитана ({read.kind})", now)
        return len(closed)


def sweep(uow_factory: Callable[[], Any], techcards_factory, now: datetime, *, after: UUID | None = None, limit: int = TASKS_PER_RUN,
          seconds: float = SECONDS_PER_RUN, clock: Callable[[], float] = time.perf_counter) -> SweepRun:
    """Один проход: до `limit` заданий и не дольше `seconds` (начатое задание доделывается), по порядку id после `after` — задания,
    которым закрываться рано, остальных не заслоняют."""
    until = clock() + seconds
    with uow_factory() as uow:
        found = candidates(uow.session, after, limit)
        uow.session.rollback()
    closed, errors, last = 0, [], None
    for task_id in found:
        if last is not None and clock() >= until:
            break
        last = task_id
        try:
            closed += close_task(uow_factory, techcards_factory, task_id, now)
        except Exception as error:  # noqa: BLE001 — одно задание не держит остальные; следующий проход попробует снова
            errors.append(type(error).__name__)
            _tell(task_id, f"ошибка {type(error).__name__}", now, error)
    if closed:
        log.info("Проверка коробок ОТК: закрыто %d", closed)
    return SweepRun(closed, last if len(found) == limit or last != (found[-1] if found else None) else None, tuple(errors))


def qc_box_sweep_tick(now: datetime, sessions: sessionmaker[Session], after: UUID | None = None) -> SweepRun:
    """Проход воркера (`outbox_worker.run_qc_boxes`)."""
    from app.modules.techcards.infrastructure import SqlAlchemyTechcardsUnitOfWork

    return sweep(lambda: SqlAlchemyProductionUnitOfWork(sessions), lambda: SqlAlchemyTechcardsUnitOfWork(sessions), now, after=after)
