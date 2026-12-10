"""«Проекты» глазами менеджера (UX-проход 09.12.2026, макеты manager 01/02): срок, сколько осталось рабочих дней, сколько
изготовлено и отгружено, когда придут комплектующие — то, что раньше было разложено по плану, приёмке и складу ГП.

Только чтение. Факты те же, что у производственного плана и доски приёмки (`kitset_facts`, `project_deadline`,
`work_days_left`, сводка снабжения), так что числа совпадают с теми разделами."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.modules.production.plan import (
    SupplySummary, normalize_project_number, project_terminal, summarize_journal, work_days_left,
)
from app.modules.techcards.kitsets import Kitset
from app.workflows.production_plan import project_deadline

logger = logging.getLogger(__name__)

ZERO = Decimal("0")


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

    def payload(self) -> dict[str, Any]:
        return {
            "deadline": self.deadline.isoformat() if self.deadline else None,
            "work_days_left": self.work_days_left,
            "ordered": _number(self.ordered), "made": _number(self.made), "shipped": _number(self.shipped),
            "blocker_text": self.blocker_text,
            "kit_eta": self.kit_eta.isoformat() if self.kit_eta else None,
            "terminal": self.terminal,
        }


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


def project_facts(
    kitsets: Iterable[Kitset], *, events, snapshots, cards, goods, today: date,
    holidays=frozenset(), weekdays=(0, 1, 2, 3, 4), supply: Mapping[str, SupplySummary] | None = None,
) -> dict[str, ProjectFacts]:
    """{№ проекта карточки: факты строки}. Срок — тот же порядок, что у плана: журнал → реестр → срок техкарт."""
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
        project_goods = goods_by_project.get(canon, [])
        terminal = bool(project_terminal(snapshot, entry)) or bool(
            (entry is None or entry.status is None) and snapshot is not None and snapshot.terminal
        )
        result[kitset.project] = ProjectFacts(
            deadline=deadline,
            work_days_left=work_days_left(deadline, today, holidays, weekdays),
            ordered=sum((assembly.run for assembly in kitset.assemblies if assembly.run > 0), ZERO),
            made=sum((good.accepted for good in project_goods), ZERO),
            shipped=sum((good.sent for good in project_goods), ZERO),
            blocker_text=entry.blocker.text if entry is not None and entry.blocker is not None else "",
            kit_eta=_eta(supply.get(canon)),
            terminal=terminal,
        )
    return result


def read_calendar(production_uow: Callable[[], Any] | None) -> tuple[frozenset[date], tuple[int, ...]]:
    """Праздники и рабочие дни смены цеха; без цеха — пн–пт."""
    if production_uow is None:
        return frozenset(), (0, 1, 2, 3, 4)
    try:
        with production_uow() as uow:
            return frozenset(uow.calendar.holidays()), tuple(uow.calendar.shift().weekdays)
    except Exception:  # noqa: BLE001 — a broken calendar must not take the list down
        logger.warning("projects list: shop calendar unreadable", exc_info=True)
        return frozenset(), (0, 1, 2, 3, 4)


def read_supply(requests_uow, procurement_uow) -> dict[str, SupplySummary]:
    """Сводка снабжения по проектам — та же, что колонка «Комплектующие» плана; сбой — пусто, список живёт."""
    from app.workflows.production_plan import _supply  # одна сводка на план и список проектов

    try:
        requests = () if requests_uow is None else _read(requests_uow, lambda uow: tuple(uow.requests.recent(10_000)))
        lines = () if procurement_uow is None else _read(procurement_uow, lambda uow: tuple(uow.procurement.list(limit=10_000)))
        return _supply(requests, lines)
    except Exception:  # noqa: BLE001
        logger.warning("projects list: supply unreadable", exc_info=True)
        return {}


def _read(factory, reader):
    with factory() as uow:
        return reader(uow)

