"""«Проекты» глазами менеджера (UX-проход 09.12.2026, макеты manager 01/02): срок, сколько осталось рабочих дней, сколько
изготовлено и отгружено, когда придут комплектующие — то, что раньше было разложено по плану, приёмке и складу ГП.

Только чтение. Факты те же, что у производственного плана и доски приёмки (`kitset_facts`, `project_deadline`,
`work_days_left`, сводка снабжения), так что числа совпадают с теми разделами."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.modules.production.plan import (
    SupplySummary, normalize_project_number, project_terminal, summarize_journal, work_days_left,
)
from app.modules.fulfillment.domain import item_index_key
from app.modules.techcards.kitsets import Kitset
from app.workflows.production_plan import project_deadline
from app.workflows.project_deadlines import burning

ZERO = Decimal("0")

def next_step(stage: str, *, terminal: bool, tc_ready: bool, kit_picked: bool, ordered: Decimal, made: Decimal,
              shipped: Decimal) -> str:
    """«Дальше» строки проекта — по лестнице этапов (`KIT_STAGES`, этап проекта = низший этап его КБ), а не по одной
    сумме: сделанное, но ещё не принятое на склад ГП, — шаг ОТК или приёмки, а не «Изготовить»."""
    if terminal or stage in ("Отменён", "Отгружено"):
        return ""
    left = max(made - shipped, ZERO)
    to_ship = f"Отгрузить {_number(left)} шт" if left > 0 else "Отгрузить"
    if stage == "Новый":
        if not tc_ready:
            return "Выпустить ТК"
        return "Набрать комплект" if not kit_picked else "Запустить в цех"
    if stage == "В работе":
        rest = max(ordered - made, ZERO)
        return f"Изготовить {_number(rest)} шт" if rest > 0 else "Изготовить"
    return {
        "Готово": "Сдать в ОТК",
        "ОТК": "Проверить в ОТК",
        "ОТК пройден": "Принять на склад ГП",
        "Принято складом": to_ship,
        "Упаковано": to_ship,
    }.get(stage, "")


@dataclass(frozen=True)
class ProjectFacts:
    """Строка списка проектов сверх этапа: срок, остаток рабочих дней, тираж / изготовлено / отгружено, приход."""

    deadline: date | None
    work_days_left: int | None
    ordered: Decimal
    made: Decimal
    shipped: Decimal
    blocker_text: str
    kit_eta: date | None
    terminal: bool

    @property
    def burning(self) -> bool:
        return not self.terminal and burning(self.work_days_left)

    def payload(self) -> dict[str, Any]:
        return {
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "work_days_left": self.work_days_left, "burning": self.burning,
            "ordered": _number(self.ordered), "made": _number(self.made), "shipped": _number(self.shipped),
            "blocker_text": self.blocker_text,
            "kit_eta": self.kit_eta.isoformat() if self.kit_eta else None,
            "terminal": self.terminal,
        }

    def next_step(self, stage: str, *, tc_ready: bool, kit_picked: bool) -> str:
        return next_step(stage, terminal=self.terminal, tc_ready=tc_ready, kit_picked=kit_picked,
                         ordered=self.ordered, made=self.made, shipped=self.shipped)


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _eta(summary: SupplySummary | None) -> date | None:
    """Приход комплектующих: ожидаемая дата сводки снабжения, пока не всё на складе (как колонка плана)."""
    if summary is None or not summary.eta or summary.total <= summary.stock:
        return None
    try:
        return datetime.strptime(summary.eta, "%d.%m.%Y").date()
    except ValueError:
        return None


def _kb_key(value: object) -> str:
    return item_index_key(str(value or ""))


def made_and_shipped(kitset: Kitset, goods: Iterable) -> tuple[Decimal, Decimal, Decimal]:
    """Тираж, изготовлено и отгружено по одним и тем же КБ — КБ набора: по каждой не больше её тиража. ГП других КБ
    проекта (передачи из запаса, КБ вне набора) «Сделано» выше «Тиража» не поднимают."""
    by_kb: dict[str, list] = {}
    for good in goods:
        by_kb.setdefault(_kb_key(good.item_index), []).append(good)
    ordered = made = shipped = ZERO
    for assembly in kitset.assemblies:
        if assembly.run <= 0:
            continue
        kb_goods = by_kb.get(_kb_key(assembly.index), [])
        ordered += assembly.run
        made += min(sum((good.accepted for good in kb_goods), ZERO), assembly.run)
        shipped += min(sum((good.sent for good in kb_goods), ZERO), assembly.run)
    return ordered, made, shipped


def project_facts(
    kitsets: Iterable[Kitset], *, events, snapshots, cards, goods, today: date,
    holidays=frozenset(), weekdays=(0, 1, 2, 3, 4), supply: Mapping[str, SupplySummary] | None = None,
) -> dict[str, ProjectFacts]:
    """{№ проекта карточки: факты строки}. Срок — тот же порядок, что у плана: журнал → реестр → срок техкарт;
    отменён — запись журнала «Статус проекта» сильнее реестра (как у плана)."""
    journal = summarize_journal(events)
    by_snapshot = {normalize_project_number(item.project): item for item in snapshots}
    cards_by_project: dict[str, list] = {}
    for card in cards:
        cards_by_project.setdefault(normalize_project_number(card.project), []).append(card)
    goods_by_project: dict[str, list] = {}
    for good in goods:
        goods_by_project.setdefault(normalize_project_number(good.project), []).append(good)
    supply = supply or {}
    result = {}
    for kitset in kitsets:
        canon = normalize_project_number(kitset.project)
        entry = journal.get(canon)
        snapshot = by_snapshot.get(canon)
        deadline = project_deadline(entry, snapshot, cards_by_project.get(canon, []))
        terminal = bool(project_terminal(snapshot, entry)) or bool(
            (entry is None or entry.status is None) and snapshot is not None and snapshot.terminal
        )
        ordered, made, shipped = made_and_shipped(kitset, goods_by_project.get(canon, []))
        result[kitset.project] = ProjectFacts(
            deadline=deadline,
            work_days_left=None if terminal else work_days_left(deadline, today, holidays, weekdays),
            ordered=ordered, made=made, shipped=shipped,
            blocker_text=entry.blocker.text if entry is not None and entry.blocker is not None else "",
            kit_eta=_eta(supply.get(canon)),
            terminal=terminal,
        )
    return result
