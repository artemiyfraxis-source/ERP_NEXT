"""The shop sheet «ЗАГРУЗ» as a view of the production plan: one row per project, sheet columns, day calendar.

Owner 04.10: «тут вот такое представление я хочу». SUPPLYMAP has no such screen (ProdPlan.gs only syncs the
sheet once); every column is computed from ERP facts where they exist, and a plan mark («Отметка плана»)
overrides it by hand.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from .domain import ProductionStatus, ProductionTask
from .plan import (
    PLAN_DAY_FIELD_PREFIX,
    SHOP_STATUSES,
    ProjectStage,
    SupplySummary,
    _date,
    project_markers,
)


# Owner 12.10: «Статус» листа сквозной — всегда этап проекта (как на экране «Проекты») + блокер, ручной отметки нет.
# Старые отметки `status` в журнале остаются историей; STAGE_SHOP_STATUS — только чтобы сверить их с этапом (plan_status_drift).
# 29.10: «К ЗАПУСК» / «РАСПЛАН» были этапами «КБ набрана» / «Распланировано» — теперь это отметка, не этап.
STAGE_SHOP_STATUS = {
    "В работе": "В РАБОТЕ",
    # 29.10: «Готово» — производство закончено (слово листа «ГОТОВО»); «ОТК пройден» — ближайшее слово листа тоже
    # «ГОТОВО» (своего у листа нет); старые отметки «ГОТОВО» у принятого складом тоже сходятся с этапом.
    "Готово": "ГОТОВО",
    "ОТК": "ОТК",
    "ОТК пройден": "ГОТОВО",
    "Принято складом": "ГОТОВО",
    "Упаковано": "УПАК",
    "Отгружено": "ОТГРУЖЕН",
}
# Строка «на стопе» — наверх (29.10: ХОЛД и ПАУЗА — это «СТОП»).
SHOP_HOLD = frozenset(("СТОП",))
# Работа цеха закончена: изделие принято на склад ГП и дальше («Готово» / ОТК / «ОТК пройден» ещё у цеха — строка
# активная).
SHOP_DONE_STAGES = frozenset(("Принято складом", "Упаковано", "Отгружено"))
# Производство закончено («Готово», ОТК, «ОТК пройден» и дальше): готовность 100.
SHOP_PRODUCED_STAGES = frozenset(("Готово", "ОТК", "ОТК пройден", *SHOP_DONE_STAGES))
SHEET_GROUPS = ("hold", "active", "done", "closed")
CALENDAR_BEFORE_DAYS = 7
CALENDAR_AFTER_DAYS = 60


@dataclass(frozen=True)
class SheetCell:
    value: str
    auto: str = ""
    manual: bool = False
    # Откуда значение, если не из фактов и не из собственной отметки колонки: "mark" — от ручной «Комплект набран».
    source: str = ""


@dataclass(frozen=True)
class OverdueWork:
    """Незавершённая операция, плановое окно которой закончилось раньше сегодняшнего дня: исходные даты и опоздание."""

    task: str
    stage: str
    planned_start: datetime
    planned_finish: datetime
    days_late: int


@dataclass(frozen=True)
class SheetCalendar:
    work: tuple[date, ...] = ()
    starts: tuple[tuple[date, int], ...] = ()
    notes: tuple[tuple[date, str], ...] = ()
    overdue: tuple[OverdueWork, ...] = ()


def shop_status_auto(stage: str, blocker: str = "") -> str:
    """Blocker of the journal + the ERP stage name, exactly as the projects screen shows them."""
    return ", ".join(part for part in (blocker, stage) if part)


def sheet_group(stage: str, blocker: str = "", terminal: bool = False) -> str:
    """Rows on hold go on top, finished ones (Принято складом, Упаковано, Отгружено) to the bottom, refused
    projects last."""
    if blocker in SHOP_HOLD:
        return "hold"
    if terminal:
        return "closed"
    if not blocker and stage in SHOP_DONE_STAGES:
        return "done"
    return "active"


def ready_percent(
    stage: str, tasks: Iterable[ProductionTask], processed: Mapping[UUID, Decimal],
) -> str:
    """Output against the task quantity, weighted by the operation norm; production finished (ОТК and on) is 100."""
    if stage in SHOP_PRODUCED_STAGES:
        return "100"
    total = Decimal(0)
    done = Decimal(0)
    seen = False
    for task in tasks:
        if task.status is not ProductionStatus.RUNNING:
            continue
        for operation in task.operations:
            seen = True
            weight = Decimal(max(operation.norm_seconds, 1))
            share = min(Decimal(processed.get(operation.id, 0)) / max(task.required_units(operation.id), Decimal(1)), Decimal(1))
            total += weight
            done += weight * share
    if not seen:
        return ""
    return str(int((done * 100 / total).to_integral_value(ROUND_HALF_UP))) if total else "0"


def _flag(value: bool) -> str:
    return "да" if value else "нет"


# Комплектующие проекта на листе (обход 08.12, F7) — три разных состояния, лист их не смешивает:
# «ждём» (заявки ещё не на складе — дата прихода или «Ждем»), «на складе» (всё пришло, КБ ещё не набраны — «Склад»),
# «набран» (комплект КБ уже набран или выдан — «Набран»: комплектующие ушли со склада в КБ). Набранный комплект с
# открытыми заявками (выдан частью из «Недоукомплектован») — тот же третий, но честно: «Набран частично · ждём N»,
# без ✓ в «Комплект на складе» (решение координатора 10.12). «Нет заявок» — четвёртое, пустое: ни заявок, ни набора.
KIT_NONE = "none"
KIT_WAITING = "waiting"
KIT_STOCK = "stock"
KIT_PICKED = "picked"
KIT_ARRIVAL_PICKED = "Набран"
KIT_ARRIVAL_PARTIAL = "Набран частично · ждём {open}"


@dataclass(frozen=True)
class KitSupply:
    """Состояние комплектующих проекта для «Приход комплектующих» / «Комплект на складе».

    ``open`` — позиций заявок, которых ещё нет на складе, ``eta`` — когда придёт последняя из них, ``overdue`` — эта
    дата уже прошла (сегодня по времени цеха; приход сегодня — не просрочен). У набранного комплекта открытые позиции дают
    «Набран частично · ждём N» вместо даты (дата — в подсказке) и снимают ✓ «на складе». ``picked_kbs`` / ``kbs`` — сколько
    КБ проекта набрано.
    """

    state: str
    open: int = 0
    eta: date | None = None
    overdue: bool = False
    picked_kbs: int = 0
    kbs: int = 0

    @property
    def arrival(self) -> str:
        if self.state == KIT_PICKED:
            return KIT_ARRIVAL_PARTIAL.format(open=self.open) if self.open else KIT_ARRIVAL_PICKED
        if self.state == KIT_STOCK:
            return "Склад"
        if self.state == KIT_WAITING:
            return self.eta.isoformat() if self.eta else "Ждем"
        return ""

    @property
    def partial(self) -> bool:
        """Комплект набран, а часть позиций по заявкам ещё в пути."""
        return self.state == KIT_PICKED and self.open > 0

    @property
    def present(self) -> bool:
        return self.state == KIT_STOCK or (self.state == KIT_PICKED and not self.open)


def kit_supply(*, picked: bool, stage: ProjectStage, supply: SupplySummary | None, today: date) -> KitSupply:
    """`picked` — «Комплект набран» проекта, как его показывает лист (факты или ручная отметка `project_markers`)."""
    total = supply.total if supply else 0
    open_positions = max(total - supply.stock, 0) if supply else 0
    eta = _date(supply.eta) if supply and open_positions else None
    common = dict(
        open=open_positions, eta=eta, overdue=bool(eta and eta < today),
        picked_kbs=sum(1 for kit in stage.kits if kit.kit), kbs=len(stage.kits),
    )
    if picked:
        state = KIT_PICKED
    elif not total:
        state = KIT_NONE
    elif not open_positions:
        state = KIT_STOCK
    else:
        state = KIT_WAITING
    return KitSupply(state, **common)


def sheet_cells(
    *,
    stage: ProjectStage,
    blocker: str,
    supply: SupplySummary | None,
    assigned: int,
    ready: str,
    marks: Mapping[str, str],
    today: date | None = None,
    kit: KitSupply | None = None,
) -> dict[str, SheetCell]:
    """Auto value of every sheet column next to the manual mark that overrides it (the status has no mark).

    ``kit`` — `kit_supply` of the row, computed once by the caller; without it — from ``today`` (one of the two is given).
    """
    # «ТК готова» / «Комплект набран» — the one marker rule (`project_markers`); the plan mark overrides it below.
    markers = project_markers(stage)
    if supply is None or not supply.customer_supplied:
        supplied = "НЕТ"
    elif supply.customer_supplied >= supply.total:
        supplied = "ДА"
    else:
        supplied = "Ч/Т"
    to_buy = supply.total - supply.customer_supplied if supply else 0
    # «Комплект на складе» и «Приход» знают о наборе КБ: набранный комплект — не «нет на складе, придёт 29.12».
    if kit is None:
        if today is None:
            raise ValueError("sheet_cells: give kit or today")
        kit = kit_supply(picked=project_markers(stage, marks).kit_picked, stage=stage, supply=supply, today=today)
    in_stock = kit.present
    arrival = kit.arrival
    # Комплект набран ручной отметкой, а не фактами: ячейки «на складе» и «Приход» берут это из отметки — так и говорим.
    from_mark = kit.state == KIT_PICKED and not markers.kit_auto
    auto = {
        "comment": "",
        "status": shop_status_auto(stage.status, blocker),
        "ready": ready,
        "in_plan": _flag(assigned > 0),
        "customer_supplied": supplied,
        "kit_checked": "нет",
        "kit_present": _flag(in_stock),
        # Владелец 14.10: ЗКП — «что купили», а не «есть заявки»: каждая покупная позиция (без давальческих) оплачена.
        "zkp": _flag(bool(supply) and to_buy > 0 and supply.purchased >= to_buy),
        "kit_arrival": arrival,
        "tc_ready": _flag(markers.tc_auto),
        "test_sb": "нет",
        "kit_picked": _flag(markers.kit_auto),
    }
    cells = {
        name: SheetCell(marks[name], value, True) if name in marks and name != "status" else SheetCell(value, value, False)
        for name, value in auto.items()
    }
    if from_mark:
        for name in ("kit_present", "kit_arrival"):
            if not cells[name].manual:  # `manual` stays «у ячейки своя ручная отметка, её можно сбросить»
                cells[name] = SheetCell(cells[name].value, cells[name].auto, False, "mark")
    return cells


def _operation_windows(task: ProductionTask) -> Iterable[tuple[datetime, datetime]]:
    for operation in task.operations:
        windows = [
            (share.planned_start, share.planned_finish) for share in operation.shares
            if share.planned_start and share.planned_finish
        ]
        if not windows and operation.planned_start and operation.planned_finish:
            windows = [(operation.planned_start, operation.planned_finish)]
        yield from windows


def _overdue_work(
    task: ProductionTask, processed: Mapping[UUID, Decimal], today: date,
) -> Iterable[OverdueWork]:
    """Operations of a running task not yet delivered whose whole plan window ended before today."""
    for operation in task.operations:
        windows = [
            (share.planned_start, share.planned_finish) for share in operation.shares
            if share.planned_start and share.planned_finish
        ]
        if not windows and operation.planned_start and operation.planned_finish:
            windows = [(operation.planned_start, operation.planned_finish)]
        if not windows:
            continue
        start, finish = min(item[0] for item in windows), max(item[1] for item in windows)
        last_day = (finish - timedelta(microseconds=1)).date()
        if last_day >= today:
            continue
        if Decimal(processed.get(operation.id, 0)) >= task.required_units(operation.id):
            continue
        yield OverdueWork(task.number, operation.stage, start, finish, (today - last_day).days)


def sheet_calendar(
    tasks: Iterable[ProductionTask], marks: Mapping[str, str], first: date, last: date,
    *, processed: Mapping[UUID, Decimal] | None = None, today: date | None = None,
) -> SheetCalendar:
    """Planned work days of the project's running tasks, task quantity on its first day, day notes; with `today`
    — also the unfinished work whose window is already behind (it falls outside the calendar window and would vanish)."""
    work: set[date] = set()
    starts: dict[date, int] = {}
    overdue: list[OverdueWork] = []
    for task in tasks:
        if task.status is not ProductionStatus.RUNNING:
            continue
        if today is not None:
            overdue.extend(_overdue_work(task, processed or {}, today))
        task_first: date | None = None
        for start, finish in _operation_windows(task):
            # A window ending exactly at midnight does not touch the next day.
            day, end = start.date(), (finish - timedelta(microseconds=1)).date()
            task_first = day if task_first is None else min(task_first, day)
            while day <= end:
                if first <= day <= last:
                    work.add(day)
                day += timedelta(days=1)
        if task_first is not None and first <= task_first <= last:
            starts[task_first] = starts.get(task_first, 0) + task.quantity
    notes = []
    for name, text in marks.items():
        if not name.startswith(PLAN_DAY_FIELD_PREFIX):
            continue
        try:
            day = date.fromisoformat(name[len(PLAN_DAY_FIELD_PREFIX):])
        except ValueError:
            continue
        if first <= day <= last:
            notes.append((day, text))
    overdue.sort(key=lambda item: (item.planned_finish, item.task, item.stage))
    return SheetCalendar(tuple(sorted(work)), tuple(sorted(starts.items())), tuple(sorted(notes)), tuple(overdue))


def calendar_span(today: date) -> tuple[date, date]:
    return today - timedelta(days=CALENDAR_BEFORE_DAYS), today + timedelta(days=CALENDAR_AFTER_DAYS)


__all__ = [
    "CALENDAR_AFTER_DAYS", "CALENDAR_BEFORE_DAYS", "KIT_ARRIVAL_PARTIAL", "KIT_ARRIVAL_PICKED", "KIT_NONE", "KIT_PICKED", "KIT_STOCK",
    "KIT_WAITING", "KitSupply", "SHEET_GROUPS", "kit_supply", "SHOP_DONE_STAGES", "SHOP_HOLD", "SHOP_PRODUCED_STAGES",
    "SHOP_STATUSES",
    "STAGE_SHOP_STATUS", "SheetCalendar", "SheetCell", "calendar_span", "ready_percent", "sheet_calendar",
    "sheet_cells", "sheet_group", "shop_status_auto",
]
