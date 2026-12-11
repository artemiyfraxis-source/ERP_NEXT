"""Запись «Тираж КБ1: 20 → 25 · причина: …» в журнал проекта — в той же транзакции, что и сам тираж (ревью #1343, B2).

Тираж КБ меняют три пути: окно «Изменить тираж» (причину пишет человек), «Обновить из расчёта» и лента ERP партнёра
(причину пишет сам путь). Каждый пишет карточку набора через сессию модуля техкарт; журнал проекта — таблица
производства в той же базе, поэтому запись журнала кладётся в ту же сессию: без записи тираж не меняется, без тиража
запись не появляется. Вид записи — «Комментарий» с полями КБ (`item_index`), новым тиражом (`value`), `field = "run"` и
причиной (`reason`): свой вид записи потребовал бы миграции ограничения вида журнала.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from app.modules.production.plan import PLAN_KINDS, PlanEvent, normalize_project_number
from app.modules.techcards.kitsets import Kitset

RUN_FIELD = "run"


def _number(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def run_change_text(index: str, run_from: Decimal, run_to: Decimal, reason: str) -> str:
    return f"Тираж {index}: {_number(run_from)} → {_number(run_to)} · причина: {reason}"


def run_changes(before: Kitset | None, after: Kitset) -> list[tuple[str, Decimal, Decimal]]:
    """(КБ, было, стало) — каждый тираж, который отличается между двумя версиями карточки; новой КБ «было» нет."""
    if before is None:
        return []
    changes = []
    for assembly in after.live_assemblies:
        old = before.assembly(assembly.index)
        if old is not None and old.run != assembly.run:
            changes.append((assembly.index, old.run, assembly.run))
    return changes


def record_run_changes(uow, before: Kitset | None, after: Kitset, *, reason: str, who: str, now: datetime) -> list[PlanEvent]:
    """Журнал проекта: по записи на каждый изменённый тираж, в сессии ``uow`` (карточка набора сохраняется в ней же и
    фиксируется одним `commit`)."""
    changes = run_changes(before, after)
    if not changes:
        return []
    events = SqlAlchemyPlanEventRepository(uow.session)
    project = normalize_project_number(after.project)
    return [events.add(PlanEvent(
        project=project, occurred_at=now, who=who, kind=PLAN_KINDS["note"],
        text=run_change_text(index, run_from, run_to, reason), item_index=str(index).strip().upper(),
        value=_number(run_to), field=RUN_FIELD, reason=reason,
    )) for index, run_from, run_to in changes]
