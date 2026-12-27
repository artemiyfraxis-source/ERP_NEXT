"""Трек проекта — всё, что по одному проекту создано во всех модулях, в порядке времени (ARCH-TRACK-3, C1).

Целевая модель (ARCHITECTURE.md «Один проект — один трек»): карточка проекта показывает, что по нему сделано —
от расчёта до отгрузки. Это модель чтения: ничего не пишет и не заводит таблиц. Записи берутся у модулей через их
собственные unit of work (порты чтения), а не из `audit_events` — у журнала нет колонки проекта. Исключение — «Обновить
из расчёта»: что оно изменило и что оставило, записано только в его событии аудита (`_refresh_entries`).

Вкладка «История» карточки показывает не поля записи, а её `history`: что, было → стало, кто (`HistoryRow`). Запись без
`history` — не событие (готовая продукция, которую ещё ждут): в истории её нет.

Каждый раздел необязателен: нет фабрики модуля — раздел пропущен, как `kitset_facts` читает необязательные модули. Проект сопоставляется после нормализации
(`normalize_project_number` / `project_key`), так что «719К.2» не цепляет «719К.21».
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timezone
from decimal import Decimal
from typing import Any, Iterable

from sqlalchemy import select

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.operations.domain import task_module_label
from app.modules.production.plan import (
    KB_PROGRESS_FIELDS,
    KIT_STAGES,
    MARKER_FIELDS,
    PLAN_DAY_FIELD_PREFIX,
    PLAN_KINDS,
    PLAN_STAGE_AUTO,
    PROJECT_TERMINALS,
    TC_REVIEW_VALUES,
    kit_key_from_purpose,
    normalize_project_number,
    project_from_purpose,
    stage_skipped,
)
from app.modules.techcards.kitsets import item_id, project_key
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.persistence import AuditEventRow
from app.workflows.kb_exclusion import EXCLUDED_FIELD, RESTORED_FIELD
from app.workflows.kitset_refresh import BACK_FIELD, MISSING_FIELD
from app.workflows.project_kitset import request_matches_project
from app.workflows.run_journal import RUN_FIELD

logger = logging.getLogger(__name__)

# Названия разделов — как в меню ERP.
MODULE_PROJECTS = "Проекты"
MODULE_TECHCARDS = "Техкарты"
MODULE_REQUESTS = "Заявки"
MODULE_PROCUREMENT = "Закупка"
MODULE_RECEIVING = "Приёмка"
MODULE_FULFILLMENT = "Комплектация"
MODULE_PRODUCTION = "Производство"
MODULE_SHIPPING = "Отгрузка"
# Задачи, которые арбитр поставил модулям по проекту (C2, `app.workflows.arbiter`).
MODULE_TASKS = "Задачи"

# Каждый модуль отдаёт только записи этого проекта (`for_project`: точный ключ № проекта по индексу, U06), без общего
# лимита: старый проект не пропадает за границей «первых N» всей ERP, а чтение растёт с проектом, а не со всей базой.
# Задачи арбитра и так выбираются по проекту; их предел — на один проект, недостижимый на деле.
_PROJECT_TASKS_LIMIT = 100_000


# Отборы «Истории» (чипы над таблицей): код уходит на экран, слово к нему — там.
STAGES, SCOPE, SUPPLY, MAKE, SHIP, NOTES, TASKS = "stages", "scope", "supply", "make", "ship", "notes", "tasks"


@dataclass(frozen=True)
class HistoryRow:
    """Строка «Истории» — то, что читает человек: что произошло, было → стало, кто.

    Одинаковые строки одного момента экран складывает в одну со списком КБ, поэтому то, чем они различаются, лежит
    отдельно: `number` — номер заявки, задания, поставки; `detail` — хвост одной КБ («закрыто: ПЗ-12»)."""

    what: str
    group: str
    now: str = ""
    was: str = ""
    note: str = ""
    who: str = ""
    number: str = ""
    detail: str = ""
    # Перечень («Обновить из расчёта»: что изменилось и что оставлено) — каждое предложение своей строкой.
    lines: tuple[str, ...] = ()

    def payload(self) -> dict[str, Any]:
        filled = {
            name: getattr(self, name) for name in ("now", "was", "note", "who", "number", "detail") if getattr(self, name)
        }
        return {"what": self.what, "group": self.group, **filled, **({"lines": list(self.lines)} if self.lines else {})}


@dataclass(frozen=True)
class TrackEntry:
    """Одна запись трека. `at` — момент события; None — события ещё нет или его дата не записана (такие идут в конце).
    `shown` — время выданного документа, как оно на нём стоит (`issued_local`): показывается вместо момента, порядок — по
    моменту."""

    at: datetime | None
    module: str
    kind: str
    ref: str
    status: str
    item_index: str = ""
    shown: datetime | None = None
    history: HistoryRow | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "at": self.at.isoformat() if self.at is not None else None,
            "module": self.module, "kind": self.kind, "ref": self.ref, "status": self.status,
            "item_index": self.item_index,
            **({"at_local": self.shown.isoformat()} if self.shown is not None else {}),
            **({"history": self.history.payload()} if self.history is not None else {}),
        }


def _day(value: date | None) -> datetime | None:
    return None if value is None else datetime.combine(value, time.min)


def _kb(*purposes: object) -> str:
    """КБ из НАЗНАЧЕНИЯ «708К.4 · КБ1 · Жгут»; пусто, когда в тексте КБ нет."""
    for purpose in purposes:
        _project, _bar, index = kit_key_from_purpose(purpose).partition("|")
        if index:
            return index
    return ""


def _stamp(value: datetime) -> float:
    """Сравнимое время: SQLite отдаёт naive, PostgreSQL — aware; naive считаем UTC, как план производства."""
    aware = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).timestamp()


def _read(factory: Callable[[], Any] | None, reader: Callable[[Any], list[TrackEntry]]) -> list[TrackEntry]:
    if factory is None:
        return []
    with factory() as uow:
        return reader(uow)


# ── Проекты и техкарты (Techcards) ──────────────────────────────────────


CARD_UPDATED = "Карточка проекта"
KITSET_LOADED = "techcards.kitset_loaded"


def _note_lines(text: str, indexes: Iterable[str]) -> tuple[str, ...]:
    """Замечания «Обновить из расчёта» по одному. Событие аудита хранит их одной строкой через пробел, а внутри замечания
    бывает несколько предложений, — новое начинается там, где после точки назван КБ или проект целиком."""
    names = "|".join([r"КБ[^\s:,(]*", *(re.escape(index) for index in sorted(set(indexes), key=len, reverse=True) if index)])
    starts = (rf"(?:{names})(?:[:,]|\s\(|\s(?:больше нет|снова есть|добавлена)\b)"
              r"|Заказчик: «|Заказчик в расчёте|Вместо заказчика|Ссылка на расчёт|Карточка записана|Резерв ГРН возвращённых")
    return tuple(line for line in re.split(rf"(?<=\.)\s+(?={starts})", str(text or "").strip()) if line)


def _refresh_entries(uow, kitset: Any) -> tuple[list[TrackEntry], str]:
    """→ (по записи на каждое «Обновить из расчёта», кто завёл карточку). Читается журнал аудита: по виду события и
    проекту."""
    session = getattr(uow, "session", None)
    if session is None:
        return [], ""
    rows = session.execute(
        select(AuditEventRow.occurred_at, AuditEventRow.actor_name, AuditEventRow.details)
        .where(AuditEventRow.event_type == KITSET_LOADED, AuditEventRow.details["project"].as_string() == kitset.project)
        .order_by(AuditEventRow.occurred_at)
    ).all()
    entries: list[TrackEntry] = []
    opened_by = ""
    for occurred_at, who, details in rows:
        if _stamp(occurred_at) < _stamp(kitset.created_at):
            continue  # прежняя карточка с этим номером, удалённая
        if _stamp(occurred_at) == _stamp(kitset.created_at):
            opened_by = who
            continue
        counts = ", ".join(
            f"{label} {details[key]}" for key, label in (("assemblies", "КБ в заказе"), ("lines", "строк состава"))
            if str(details.get(key) or "")
        )
        entries.append(TrackEntry(
            occurred_at, MODULE_PROJECTS, "Обновление из расчёта", kitset.project, counts,
            history=HistoryRow(
                "Обновлено из расчёта", SCOPE, now=counts, who=who,
                lines=_note_lines(details.get("notes") or "", (item.index for item in kitset.assemblies)),
            ),
        ))
    return entries, opened_by


def _project_entries(uow, project: str) -> list[TrackEntry]:
    kitset = uow.kitsets.get(project)
    entries: list[TrackEntry] = []
    if kitset is not None:
        refreshed, opened_by = _refresh_entries(uow, kitset)
        changed = kitset.updated_at > kitset.created_at
        editor = getattr(kitset, "updated_by", "")
        entries.append(TrackEntry(
            kitset.created_at, MODULE_PROJECTS, "Карточка проекта из расчёта", kitset.project, "Создана",
            history=HistoryRow("Проект заведён", SCOPE, who=opened_by or ("" if changed else editor),
                               now="из расчёта" if getattr(kitset, "calc_source", "") else ""),
        ))
        entries += refreshed
        if changed:
            entries.append(TrackEntry(
                kitset.updated_at, MODULE_PROJECTS, CARD_UPDATED, kitset.project, "Обновлена",
                history=HistoryRow(CARD_UPDATED, SCOPE, now="последняя правка", who=editor),
            ))
    canon = project_key(project)
    for card in sorted((card for card in uow.techcards.for_project(project) if project_key(card.project) == canon),
                       key=lambda card: (card.item_index, card.created_at)):
        ref = item_id(card.project, card.item_index)
        index = card.item_index.strip().upper()
        entries.append(TrackEntry(card.created_at, MODULE_TECHCARDS, "Техкарта изделия", ref, "Черновик", index,
                                  history=HistoryRow("Техкарта", MAKE, now="заведена")))
        if card.status is TechcardStatus.ISSUED:
            revision = f" (редакция {card.revision})" if card.revision > 1 else ""
            entries.append(TrackEntry(card.issued_at, MODULE_TECHCARDS, "Техкарта выдана", ref + revision, "Выдана", index,
                                      card.issued_local,
                                      HistoryRow("Техкарта", MAKE, now=f"выдана, ревизия {card.revision}")))
    return entries


# ── Заявки, закупка, приёмка ─────────────────────────────────────────────


def _request_entries(uow, canon: str, kb_of_request: dict[Any, str]) -> list[TrackEntry]:
    """Заявки проекта; `kb_of_request` заполняется для закупки: {id заявки: КБ}."""
    entries: list[TrackEntry] = []
    for request in sorted((request for request in uow.requests.for_project(canon) if request_matches_project(canon, request)),
                          key=lambda request: (request.created_at, request.legacy_id)):
        index = _kb(request.purpose, request.designation)
        kb_of_request[request.id] = index
        entries.append(TrackEntry(
            request.created_at, MODULE_REQUESTS, "Заявка на закупку", request.legacy_id or str(request.id),
            request.status.value, index,
            history=HistoryRow("Заявка на закупку", SUPPLY, now=_current(request.status.value),
                               number=request.legacy_id, who=request.actor.name),
        ))
    return entries


def _procurement_entries(
    uow, canon: str, kb_of_request: dict[Any, str], kb_of_line: dict[Any, str],
) -> list[TrackEntry]:
    """Строки закупки проекта — по заявке или по № проекта; `kb_of_line` заполняется для приёмки: {id строки: КБ}."""
    entries: list[TrackEntry] = []
    lines = [
        line for line in uow.procurement.for_project(canon, tuple(kb_of_request))
        if line.source_request_id in kb_of_request
        or (line.project_reference and normalize_project_number(line.project_reference) == canon)
    ]
    for line in sorted(lines, key=lambda line: (line.created_at, line.legacy_id)):
        index = kb_of_request.get(line.source_request_id, "")
        kb_of_line[line.id] = index
        ref = line.legacy_id or str(line.id)
        entries.append(TrackEntry(
            line.created_at, MODULE_PROCUREMENT, "Позиция закупки", ref, line.status.value, index,
            history=HistoryRow("Позиция закупки", SUPPLY, now=_current(line.status.value), number=line.legacy_id),
        ))
        if line.paid_at is not None:
            entries.append(TrackEntry(line.paid_at, MODULE_PROCUREMENT, "Оплата поставщику", ref, "Оплачено", index,
                                      history=HistoryRow("Оплата поставщику", SUPPLY, now="оплачено", number=line.legacy_id)))
    return entries


def _receiving_entries(uow, canon: str, kb_of_line: dict[Any, str]) -> list[TrackEntry]:
    entries: list[TrackEntry] = []
    mine = [
        line for line in uow.receiving.for_project(canon, tuple(kb_of_line))
        if line.procurement_line_id in kb_of_line
        or canon in (project_from_purpose(line.purpose), project_from_purpose(line.goal))
    ]
    for line in sorted(mine, key=lambda line: (line.created_at, line.legacy_id)):
        index = kb_of_line.get(line.procurement_line_id) or _kb(line.purpose, line.goal)
        entries.append(TrackEntry(
            line.created_at, MODULE_RECEIVING, "Поставка ожидается", line.legacy_id, line.status.value, index,
            history=HistoryRow("Поставка ожидается", SUPPLY, now=_current(line.status.value), number=line.legacy_id),
        ))
        if line.inspected_on is not None:
            entries.append(TrackEntry(
                _day(line.inspected_on), MODULE_RECEIVING, "Входной контроль", line.grn or line.legacy_id,
                line.status.value, index,
                history=HistoryRow("Входной контроль", SUPPLY, now=_current(line.status.value),
                                   number=line.grn or line.legacy_id),
            ))
    return entries


# ── Комплектация, производство, отгрузка ─────────────────────────────────


def _fulfillment_entries(uow, canon: str) -> list[TrackEntry]:
    entries: list[TrackEntry] = []
    mine = [request for request in uow.fulfillment.for_project(canon) if project_from_purpose(request.purpose) == canon]
    for request in sorted(mine, key=lambda request: (request.created_at, request.number)):
        index = _kb(request.purpose)
        entries.append(TrackEntry(
            request.created_at, MODULE_FULFILLMENT, "Запрос на комплектацию", request.number, request.status.value, index,
            history=HistoryRow("Отправлено на комплектацию", SUPPLY, now=_current(request.status.word), number=request.number,
                               who=request.requester),
        ))
        if request.at_issued is not None:
            entries.append(TrackEntry(
                request.at_issued, MODULE_FULFILLMENT, "Комплект выдан в цех", request.number,
                FulfillmentStatus.ISSUED.value, index,
                history=HistoryRow("Комплект выдан в цех", SUPPLY, number=request.number,
                                   who=request.handouts[-1].issued_by if request.handouts else ""),
            ))
    return entries


def _production_entries(uow, canon: str) -> list[TrackEntry]:
    tasks = sorted(
        (task for task in uow.production.for_project(canon) if normalize_project_number(task.project) == canon),
        key=lambda task: (task.created_at, task.number),
    )
    # Операция выполнена, когда по ней сдано не меньше количества задания (`prodOpState_` в production/api.py).
    done: dict[Any, list[Any]] = {}
    if tasks:
        for output in uow.outputs.active_for_tasks(tuple(task.id for task in tasks)):
            totals = done.setdefault(output.operation_id, [0, output.finished_at])
            totals[0] += output.good_quantity + output.defect_quantity
            totals[1] = max(totals[1], output.finished_at, key=_stamp)
    entries: list[TrackEntry] = []
    for task in tasks:
        index = task.item.strip().upper()
        entries.append(TrackEntry(
            task.created_at, MODULE_PRODUCTION, "Задание запущено", task.number, task.status.value, index,
            history=HistoryRow("Задание запущено", MAKE, now=_current(task.status.value), number=task.number,
                               who=task.launched_by),
        ))
        for operation in task.operations:
            processed, finished_at = done.get(operation.id, (0, None))
            if processed and task.stage_done(operation.id, processed):
                entries.append(TrackEntry(
                    finished_at, MODULE_PRODUCTION, "Операция выполнена",
                    f"{task.number} · {operation.stage or operation.code}", "Выполнена", index,
                    history=HistoryRow("Операция выполнена", MAKE, now=operation.stage, number=task.number),
                ))
    return entries


def _by(event: Any) -> str:
    return f" · {event.who}" if event.who else ""


# Имена отметок плана в «Истории» — как их зовут колонки «Загрузки цеха»; две отметки проекта — как в шапке карточки.
_MARK_LABELS = {
    "comment": "Комментарий плана", "status": "Статус в загрузке цеха", "ready": "Готовность", "in_plan": "В плане",
    "customer_supplied": "Давальческое", "kit_checked": "Комплект проверен", "kit_present": "Комплект на складе",
    "zkp": "Закуплено", "kit_arrival": "Приход комплектующих", "test_sb": "Тестовая сборка",
    **{name: f"Отметка «{label}»" for name, label in MARKER_FIELDS.items()},
}
_CLOSED_TAIL = " — закрыто: "  # `stage_cascade.KbCascade.journal_note`


def _current(status: str) -> str:
    """Слово статуса — то, что сейчас, а не то, что было в момент записи: так и сказано."""
    return f"сейчас: {status}" if status else ""


def _ru(value: object) -> str:
    """Дата ISO — по-русски; иначе как есть."""
    text = str(value or "")
    try:
        return date.fromisoformat(text).strftime("%d.%m.%Y") if len(text) == 10 else text
    except ValueError:
        return text


def _change(text: str) -> tuple[str, str, str]:
    """«A → B · остальное» → (A, B, остальное); без стрелки в первой части — ("", "", текст)."""
    head, _dot, rest = text.partition(" · ")
    was, arrow, now = head.partition(" → ")
    return (was.strip(), now.strip(), rest) if arrow else ("", "", text)


def _reason(event: Any) -> str:
    return f"причина: {event.reason}" if event.reason else ""


def _stage_history(event: Any) -> HistoryRow:
    was, now, rest = _change(event.text)
    parts = rest.split(" · ") if rest else []
    closed = next((at for at, part in enumerate(parts) if _CLOSED_TAIL in part), len(parts))
    if now:
        note, detail = " · ".join(parts[:closed]), " · ".join(parts[closed:])
    else:  # запись до «было → стало»: текст — причина
        note, detail = _reason(event) or (f"причина: {event.text}" if event.text else ""), ""
    if event.value == PLAN_STAGE_AUTO:
        now = f"{now.removesuffix('(авто)').strip()} (по фактам)".strip() if now else "по фактам"
    else:
        now = event.value
    return HistoryRow("Этап", STAGES, now=now, was=event.from_value or was, note=note, detail=detail, who=event.who)


def _note_history(event: Any) -> HistoryRow:
    """Записи вида «Комментарий»: их пишут и люди, и сами команды ERP — по полю записи или началу её текста."""
    who, text = event.who, event.text
    index = event.item_index.strip()
    said = text.removeprefix(f"{index} ") if index else text
    if event.field == RUN_FIELD:
        was, now, rest = _change(text.partition(": ")[2])
        return HistoryRow("Тираж", SCOPE, now=now or event.value, was=was, note=rest or _reason(event), who=who)
    if event.field == EXCLUDED_FIELD:
        return HistoryRow("Состав заказа", SCOPE, now="снята с заказа", was="в заказе", note=_reason(event), who=who)
    if event.field == RESTORED_FIELD:
        return HistoryRow("Состав заказа", SCOPE, now="в заказе", was="снята с заказа", note=_reason(event), who=who)
    if event.field in (MISSING_FIELD, BACK_FIELD):
        return HistoryRow("КБ в расчёте", SCOPE, now=said, who=who)
    for start, what in (("Папка проекта: ", "Папка проекта"), ("проект переименован ", "Номер проекта")):
        was, now, rest = _change(text.removeprefix(start))
        if text.startswith(start) and now:
            return HistoryRow(what, SCOPE, now=now, was=was, note=rest, who=who)
    if text.startswith("Печать чертежей: "):
        return HistoryRow("Печать чертежей", MAKE, now=text.partition(": ")[2], who=who)
    return HistoryRow("Комментарий", NOTES, now=text, who=who)


def _mark_history(event: Any, before: dict[tuple[str, ...], str]) -> HistoryRow:
    name = event.field
    if name.startswith(PLAN_DAY_FIELD_PREFIX):
        what = f"Отметка на {_ru(name[len(PLAN_DAY_FIELD_PREFIX):])}"
    else:
        what = _MARK_LABELS.get(name, "Отметка плана")
        if name not in _MARK_LABELS:
            logger.warning("project history: plan mark %r has no Russian label", name)
    empty = "пусто" if name == "comment" or name.startswith(PLAN_DAY_FIELD_PREFIX) else PLAN_STAGE_AUTO
    value = _ru(event.text if name == "comment" else event.value)
    value = empty if not value or value == PLAN_STAGE_AUTO else f"{value} %" if name == "ready" else value
    key = ("mark", name)
    was, before[key] = before.get(key, empty), value
    return HistoryRow(what, STAGES, now=value, was=was, who=event.who)


def _progress_history(event: Any, before: dict[tuple[str, ...], Any]) -> HistoryRow:
    """«Количество КБ»: только изменившиеся счётчики; хвост текста — поднятые автоматически и предупреждения."""
    key = ("progress", event.item_index)
    old, counts = before.get(key) or {}, event.progress.counts() if event.progress is not None else {}
    before[key] = counts

    def number(value: int | None) -> str:
        return "—" if value is None else str(value)

    changed = [f"{label} {number(old.get(name))} → {number(counts.get(name))}"
               for name, label in KB_PROGRESS_FIELDS.items() if old.get(name) != counts.get(name)]
    if not counts:
        return HistoryRow("Количества", STAGES, now=event.text, who=event.who)
    return HistoryRow("Количества", STAGES, now=", ".join(changed) or "без изменений", who=event.who,
                      note=" · ".join(event.text.split(" · ")[len(KB_PROGRESS_FIELDS):]))


def _plan_history(event: Any, before: dict[tuple[str, ...], Any]) -> HistoryRow:
    """Строка «Истории» одной записи журнала плана. ``before`` — прежние значения отметок, проверок ТК, блокера и
    счётчиков по ходу журнала: в самой записи их нет."""
    kind = event.kind
    if kind == PLAN_KINDS["stage"]:
        return _stage_history(event)
    if kind == PLAN_KINDS["mark"]:
        return _mark_history(event, before)
    if kind == PLAN_KINDS["progress"]:
        return _progress_history(event, before)
    if kind == PLAN_KINDS["note"]:
        return _note_history(event)
    if kind == PLAN_KINDS["deadline"]:
        was, now, rest = _change(event.text)
        shown = event.deadline.strftime("%d.%m.%Y") if event.deadline else "без дедлайна"
        old, before[("deadline",)] = before.get(("deadline",), ""), shown
        return HistoryRow("Дедлайн", SCOPE, now=now or shown, was=was or old, note=rest, who=event.who)
    if kind == PLAN_KINDS["block"]:
        old, before[("block",)] = before.get(("block",)) or "нет", event.blocker
        return HistoryRow("Блокер", STAGES, now=event.blocker, was=old, note=event.text, who=event.who)
    if kind == PLAN_KINDS["unblock"]:
        old, before[("block",)] = before.get(("block",)) or event.blocker, ""
        return HistoryRow("Блокер", STAGES, now="снят", was=old, note=event.text, who=event.who)
    if kind == PLAN_KINDS["tcReview"]:
        key = ("review", event.item_index)
        old, before[key] = before.get(key, TC_REVIEW_VALUES[0]), event.value
        return HistoryRow("Проверка ТК", STAGES, now=event.value, was=old, note=event.text, who=event.who)
    if kind == PLAN_KINDS["status"]:
        if event.value in PROJECT_TERMINALS:
            return HistoryRow("Статус проекта", STAGES, now=event.value, was="в работе",
                              note=_reason(event) or (f"причина: {event.text}" if event.text not in ("", event.value) else ""),
                              who=event.who)
        return HistoryRow("Статус проекта", STAGES, now="в работе", was=event.from_value or PROJECT_TERMINALS[0],
                          note=_reason(event), who=event.who)
    logger.warning("project history: journal kind %r has no row", kind)
    return HistoryRow(kind, STAGES, now=" · ".join(part for part in (event.value, event.text) if part), who=event.who)


def _stage_entry(event: Any) -> TrackEntry:
    """Одна ручная смена этапа КБ журнала плана — одна запись: этап, на который поставили, и какие пропущены."""
    index = event.item_index
    at = event.occurred_at
    reason = f" · причина: {event.reason}" if event.reason else ""

    def entry(ref: str, status: str) -> TrackEntry:
        return TrackEntry(at, MODULE_PRODUCTION, "Этап КБ", ref, status, index)

    if event.value == PLAN_STAGE_AUTO:
        return entry(PLAN_STAGE_AUTO, f"этап снова по фактам{_by(event)}{reason}")
    before = event.from_value
    if before in KIT_STAGES and event.value in KIT_STAGES and KIT_STAGES.index(event.value) < KIT_STAGES.index(before):
        return entry(event.value, f"возврат вручную {before} → {event.value}{reason}{_by(event)}")
    skipped = stage_skipped(before, event.value)
    passed = f" · пропущены: {', '.join(skipped)}" if skipped else ""
    return entry(event.value, f"выставлен вручную{_by(event)}{passed}{reason}")


def _plan_entry(event: Any) -> TrackEntry:
    """Запись журнала плана в полях трека; `history` к ней ставит `_plan_entries`."""
    at, index = event.occurred_at, event.item_index
    if event.kind == PLAN_KINDS["stage"]:
        return _stage_entry(event)
    if event.kind == PLAN_KINDS["block"]:
        text = f" · {event.text}" if event.text else ""
        return TrackEntry(at, MODULE_PRODUCTION, "Блокер", event.blocker, f"поставлен{_by(event)}{text}")
    if event.kind == PLAN_KINDS["unblock"]:
        return TrackEntry(at, MODULE_PRODUCTION, "Блокер", event.blocker, f"снят{_by(event)}")
    if event.kind == PLAN_KINDS["status"]:
        reason = f" · причина: {event.reason}" if event.reason else ""
        if event.value in PROJECT_TERMINALS:
            return TrackEntry(at, MODULE_PRODUCTION, "Статус проекта", event.value, f"выставлен{_by(event)}{reason}")
        return TrackEntry(at, MODULE_PRODUCTION, "Статус проекта", event.from_value, f"возвращён в работу{_by(event)}{reason}")
    return TrackEntry(at, MODULE_PROJECTS, event.kind, "", event.text or _ru(event.value), index)


def _plan_entries(uow, canon: str) -> list[TrackEntry]:
    """Журнал проекта целиком: этапы, блокеры, закрытия, отметки, дедлайн, тираж, снятие КБ, комментарии. Карточка
    показывала из него только последние 30 записей."""
    before: dict[tuple[str, ...], Any] = {}
    return [replace(_plan_entry(event), history=_plan_history(event, before)) for event in uow.plan_events.of_project(canon)]


def _number(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _good_entries(uow, canon: str) -> list[TrackEntry]:
    entries: list[TrackEntry] = []
    mine = [good for good in uow.goods.for_project(canon) if normalize_project_number(good.project) == canon]
    for good in sorted(mine, key=lambda good: (good.item_index, good.article)):
        index = good.item_index.strip().upper()
        ref = good.grn or good.article or item_id(good.project, good.item_index)
        if good.accepted > 0:
            status = f"Принято {_number(good.accepted)} из {_number(good.ordered)} {good.unit}".strip()
            entries.append(TrackEntry(
                _day(good.received_at), MODULE_SHIPPING, "Готовая продукция принята", ref, status, index,
                history=HistoryRow("Принято на склад ГП", SHIP, now=status.removeprefix("Принято "), number=good.grn or ""),
            ))
        else:
            status = f"В очереди: {_number(good.ordered)} {good.unit}".strip()
            entries.append(TrackEntry(None, MODULE_SHIPPING, "Готовая продукция ожидается", ref, status, index))
    return entries


def _shipment_entries(uow, canon: str) -> list[TrackEntry]:
    entries: list[TrackEntry] = []
    for shipment in sorted(uow.shipments.for_project(canon), key=lambda shipment: (shipment.created_at, shipment.number)):
        lines = [line for line in shipment.lines if normalize_project_number(line.project) == canon]
        if not lines:
            continue
        indexes = sorted({line.item_index.strip().upper() for line in lines if line.item_index.strip()})
        index = ", ".join(indexes)
        entries.append(TrackEntry(
            shipment.created_at, MODULE_SHIPPING, "Отправка оформлена", shipment.pl_number or shipment.label, shipment.status.value, index,
            history=HistoryRow("Отправка оформлена", SHIP, now=_current(shipment.status.value), number=shipment.pl_number),
        ))
        if shipment.shipped_at is not None:
            entries.append(TrackEntry(
                _day(shipment.shipped_at), MODULE_SHIPPING, "Отправка уехала", shipment.pl_number or shipment.label, "Отгружена", index,
                history=HistoryRow("Отправка уехала", SHIP, number=shipment.pl_number,
                                   now=f"{_number(sum((line.picked for line in lines), Decimal(0)))} шт"),
            ))
    return entries


def _task_entries(uow, canon: str) -> list[TrackEntry]:
    """Задача модулю: вид — её текст, номер — кому она («Производство»), статус — «Открыта»/«Закрыта»."""
    return [
        TrackEntry(task.created_at, MODULE_TASKS, task.title, task_module_label(task.module), task.status_label,
                   task.item_index,
                   history=HistoryRow("Задача разделу", TASKS, now=task.title, who="ERP",
                                      note=f"{task_module_label(task.module)}, {_current(task.status_label.lower())}"))
        for task in uow.project_tasks.list(project=canon, limit=_PROJECT_TASKS_LIMIT)
    ]


def _without_named_edit(entries: list[TrackEntry]) -> list[TrackEntry]:
    """«Карточка проекта · последняя правка» — без неё, когда сама правка (тираж, снятие КБ, обновление из расчёта) уже
    стоит в истории этим же моментом."""
    named = {_stamp(entry.at) for entry in entries
             if entry.at is not None and entry.history is not None and entry.history.what != CARD_UPDATED}
    return [entry for entry in entries
            if not (entry.kind == CARD_UPDATED and entry.at is not None and _stamp(entry.at) in named)]


def _order(entries: Iterable[TrackEntry]) -> list[TrackEntry]:
    """По времени; без даты — в конец. Сортировка устойчива: при равном времени остаётся порядок разделов."""
    return sorted(entries, key=lambda entry: (entry.at is None, 0.0 if entry.at is None else _stamp(entry.at)))


def project_track(
    project: str, *,
    techcards: Callable[[], Any] | None = None,
    requests: Callable[[], Any] | None = None,
    procurement: Callable[[], Any] | None = None,
    receiving: Callable[[], Any] | None = None,
    fulfillment: Callable[[], Any] | None = None,
    production: Callable[[], Any] | None = None,
    shipping: Callable[[], Any] | None = None,
    tasks: Callable[[], Any] | None = None,
) -> list[TrackEntry]:
    """Трек проекта из фабрик unit of work модулей; нет фабрики — раздел пропущен. Ничего не пишет.
    `tasks` — unit of work операций (задачи арбитра); при равном времени задача идёт после записи, что её родила."""
    canon = normalize_project_number(project)
    if not canon:
        return []
    kb_of_request: dict[Any, str] = {}
    kb_of_line: dict[Any, str] = {}
    entries = _read(techcards, lambda uow: _project_entries(uow, project))
    entries += _read(requests, lambda uow: _request_entries(uow, canon, kb_of_request))
    entries += _read(procurement, lambda uow: _procurement_entries(uow, canon, kb_of_request, kb_of_line))
    entries += _read(receiving, lambda uow: _receiving_entries(uow, canon, kb_of_line))
    entries += _read(fulfillment, lambda uow: _fulfillment_entries(uow, canon))
    entries += _read(production, lambda uow: _production_entries(uow, canon) + _plan_entries(uow, canon))
    entries += _read(shipping, lambda uow: _good_entries(uow, canon) + _shipment_entries(uow, canon))
    entries += _read(tasks, lambda uow: _task_entries(uow, canon))
    return _order(_without_named_edit(entries))
