"""Простои с причинами (владелец, 13.10.2026). Идея — «Причины и длительность свободных интервалов» из
PRODUCTION_PLANNER Василия (src/domain/idle.ts, перенос с разрешения автора): у него простои выводятся из расчётного
плана, в ERP их отмечает цех — монтажник или мастер.

Простой — остановка работы по заданию: монтажник по своей операции (или мастер за него) либо мастер по заданию
целиком. Причина — из короткого списка; у «Другое» обязателен комментарий. Начало пишется нажатием «Простой»,
конец — «Закончить простой»; у задания открыт не больше одного простоя (база держит частичным UNIQUE).

Простой станка (владелец, 20.11.2026; миграция 0209): у станка без управления — простой самого станка
(`equipment_id`), без задания и операции, задание он не останавливает. У станка открыт не больше одного простоя
(частичный UNIQUE). Отмечают и заканчивают его на карточке станка (app/workflows/manual_jobs_api.py).

Отчёт за период суммирует длительность простоев по причинам или по сотрудникам: в период входит только часть
простоя, попавшая в его дни; открытый простой считается до «сейчас». Рядом — работа из журнала рабочего времени
(migration 0105) за тот же период: какую долю времени цех стоял."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Iterable
from uuid import UUID

from app.shared.clock import as_utc, shop_moment

from .domain import ProductionValidationError


class DowntimeReason(str, Enum):
    NO_MATERIAL = "no_material"
    NO_DRAWING = "no_drawing"
    EQUIPMENT = "equipment"
    WAITING_QC = "waiting_qc"
    OTHER = "other"


REASON_NAMES: dict[DowntimeReason, str] = {
    DowntimeReason.NO_MATERIAL: "Нет материала",
    DowntimeReason.NO_DRAWING: "Нет чертежа / ТК",
    DowntimeReason.EQUIPMENT: "Оборудование",
    DowntimeReason.WAITING_QC: "Ждёт ОТК",
    DowntimeReason.OTHER: "Другое",
}

COMMENT_LIMIT = 500
# Отчёт группируется по причине или по сотруднику; простой задания целиком — строка «Задание целиком».
REPORT_KEYS = ("reason", "operator")
WHOLE_TASK = "Задание целиком"
MACHINE = "Станок"


class DowntimeConflict(Exception):
    """Простой уже открыт или уже закончен другим нажатием."""


def instant(value: datetime) -> datetime:
    """Момент в UTC для сравнения и длительности: SQLite отдаёт время без пояса (это время цеха на стене), PostgreSQL —
    с поясом. Разность двух моментов одного пояса — разность часов на стене: в день перевода часов она врёт на час."""
    return as_utc(shop_moment(value))


# Устаревшее имя (один релиз, для веток, которые его импортируют — PR #628): момент по времени цеха.
moscow = shop_moment


@dataclass(frozen=True)
class Downtime:
    id: UUID
    task_id: UUID | None
    operation_id: UUID | None
    # Чей простой: монтажник; None — задание стоит целиком (отметил мастер).
    operator_id: UUID | None
    operator_name: str
    reason: DowntimeReason
    comment: str
    started_at: datetime
    started_by_id: UUID
    started_by_name: str
    # Копия задания на момент начала: отчёт не зависит от того, что задание потом переделали или удалили.
    project: str
    task_number: str
    item: str
    stage: str = ""
    ended_at: datetime | None = None
    ended_by_id: UUID | None = None
    ended_by_name: str = ""
    # Простой станка: станок БД.ОБ (`equipment_units`), задания и операции нет; `item` — станок на момент начала.
    equipment_id: UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "comment", str(self.comment or "").strip())
        if not isinstance(self.reason, DowntimeReason):
            raise ProductionValidationError("Причина простоя — из списка")
        if len(self.comment) > COMMENT_LIMIT:
            raise ProductionValidationError(f"Комментарий к простою — не длиннее {COMMENT_LIMIT} символов")
        if self.reason is DowntimeReason.OTHER and not self.comment:
            raise ProductionValidationError("У причины «Другое» напишите, что случилось")
        if (self.ended_at is None) != (self.ended_by_id is None):
            raise ProductionValidationError("Конец простоя пишется вместе с тем, кто его закончил")
        if self.ended_at is not None and instant(self.ended_at) < instant(self.started_at):
            raise ProductionValidationError("Конец простоя раньше начала")
        if self.equipment_id is not None and (self.task_id is not None or self.operation_id is not None):
            raise ProductionValidationError("Простой станка отмечается без задания")

    @property
    def open(self) -> bool:
        return self.ended_at is None

    @property
    def reason_name(self) -> str:
        return REASON_NAMES[self.reason]

    def close(self, at: datetime, by_id: UUID, by_name: str) -> "Downtime":
        if not self.open:
            raise DowntimeConflict("Простой уже закончен")
        if instant(at) < instant(self.started_at):
            raise ProductionValidationError("Конец простоя раньше начала")
        return replace(self, ended_at=at, ended_by_id=by_id, ended_by_name=by_name)

    def seconds_within(self, since: datetime, until: datetime, now: datetime) -> int:
        """Сколько секунд простоя попало в [since, until); открытый — до «сейчас»."""
        start = max(instant(self.started_at), instant(since))
        end = min(instant(self.ended_at if self.ended_at is not None else now), instant(until))
        return max(0, int((end - start).total_seconds()))


@dataclass(frozen=True)
class ReportRow:
    key: str
    label: str
    count: int
    seconds: int
    open: int
    # Простой станка (миграция 0209) — время станка, не людей: в итог и «Простои к работе» не входит.
    machine: bool = False


def report(
    downtimes: Iterable[Downtime], *, by: str, since: datetime, until: datetime, now: datetime,
) -> list[ReportRow]:
    """Сумма простоев за период: по причинам — в порядке списка причин (без пустых), простои станков — отдельными
    строками «Станок: <причина>» после них; по сотрудникам — по убыванию, станок — строкой «Станок <станок>»."""
    if by not in REPORT_KEYS:
        raise ProductionValidationError("Отчёт по простоям группируется по причине или по сотруднику")
    sums: dict[str, list] = {}
    for item in downtimes:
        seconds = item.seconds_within(since, until, now)
        if seconds <= 0:
            continue
        machine = item.equipment_id is not None
        if by == "reason":
            key, label = ((f"machine:{item.reason.value}", f"{MACHINE}: {item.reason_name}") if machine
                          else (item.reason.value, item.reason_name))
        elif item.operator_id:
            key, label = str(item.operator_id), item.operator_name
        elif machine:
            key, label = f"machine:{item.equipment_id}", f"{MACHINE} {item.item}".strip()
        else:
            key, label = "task", WHOLE_TASK
        row = sums.setdefault(key, [label, 0, 0, 0, machine])
        row[1] += 1
        row[2] += seconds
        row[3] += int(item.open)
    rows = [ReportRow(key, label, count, seconds, opened, machine)
            for key, (label, count, seconds, opened, machine) in sums.items()]
    if by == "reason":
        order = {reason.value: position for position, reason in enumerate(DowntimeReason)}
        return sorted(rows, key=lambda row: (row.machine, order[row.key.removeprefix("machine:")]))
    return sorted(rows, key=lambda row: (row.machine, -row.seconds, row.label))


def people_total(rows: Iterable[ReportRow]) -> tuple[int, int]:
    """Итог простоев людей и заданий (секунды, случаи) — без простоев станков: к нему считают «Простои к работе»."""
    people = [row for row in rows if not row.machine]
    return sum(row.seconds for row in people), sum(row.count for row in people)
