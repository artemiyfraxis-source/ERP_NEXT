"""Арбитр ERP (ARCH-TRACK-3, C2): события модулей → задачи модулям по проекту.

Целевая модель (ARCHITECTURE.md «Один проект — один трек»): арбитр по триггерам раздаёт задачи в нужные модули, итог
собирается в карточке проекта. Правила декларативные: `RULES` — {тип события журнала → вид задачи}, `KINDS` — кому
задача, как она звучит и по какому факту считается сделанной. Модули об арбитре не знают: триггеры — события
`audit_events`, которые они уже пишут в той же транзакции, что и само действие.

Событие становится задачей через outbox, как у остальных обработчиков `outbox_worker`:
1. `feed_triggers` (таймер воркера) кладёт в тему `arbiter.trigger` события журнала с типом из `RULES`, которых ещё
   нет в outbox. Id сообщения = id события, ключ — `arbiter.trigger:<id события>`: событие попадает в очередь один раз.
2. `dispatch_next_trigger` (обработчик outbox) применяет правило. Повтор того же события (сообщение переотправлено,
   outbox почищен) вторую задачу не ставит: уникальность (kind, source_event_id) в `project_tasks` и проверка до
   вставки. Пока по той же КБ открыта задача того же вида, новую не ставит (пять коробок в ГП — одна «Оформить
   отгрузку»). Дело уже сделано к моменту обработки (задание запущено раньше) — задачи нет.
3. `close_followed_up` (таймер воркера) закрывает открытые задачи, дело по которым сделано: задание цеха запущено →
   «Поставить в план» и «Задание можно запускать»; отправка с этой позицией ГП оформлена → «Оформить отгрузку».
   Дело закрыто и тогда, когда делать уже нечего (SH-10, 18.12.2026: в карточке висело 114 задач): КБ принята на склад
   ГП целиком → план и запуск; вся принятая ГП КБ уже набрана в отправки или ждёт набора в открытой заявке → отгрузка.
   Каждое закрытие пишет событие журнала с правилом и заданием. Остальное закрывают руками
   (POST /api/project-tasks/{id}/close); ошибочное закрытие плана/запуска администратор отменяет (…/reopen).

Цеховые уведомления (`NOTICES`) идут тем же ходом, но вместо задачи кладут в outbox `notification.requested` по одному
сообщению на человека и событие (ключ — id события и id человека, повтор ничего не добавляет): коробка сдана (или
исправлена) → монтажникам операций, которые её берут на вход (подтверждения мастером нет с 13.10 — коробку последней
операции проверяет ОТК, её на вход никто не берёт); возвращена ОТК → сдавшему.

Этапы закупки и приёмки остаются в `procurement_stage` / `receipt_stage` — арбитр их не дублирует.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.modules.fulfillment.domain import project_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository
from app.modules.operations.domain import ARBITER_NAME, TASK_CLOSED_EVENT, TASK_REOPENED_EVENT, ProjectTask
from app.modules.operations.infrastructure import SqlAlchemyProjectTaskRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionOperationInputRow,
    ProductionOperationOperatorRow,
    ProductionOperationRow,
    ProductionTaskRow,
)
from app.modules.production.launchable import route_from_document, stage_name
from app.modules.production.plan import kit_key_from_purpose, normalize_project_number
from app.modules.production.traceability import TAKEABLE_BOX, BoxStatus
from app.modules.shipping.domain import ShipmentStatus
from app.modules.shipping.infrastructure import (
    FinishedGoodRow,
    ShipmentLineRow,
    ShipmentRow,
    SqlAlchemyFinishedGoodsRepository,
)
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import MOSCOW
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.shared.notifications import notification_requested, publish_notification
from app.shared.persistence import AuditEventRow, OutboxMessageRow, SqlAlchemyAuditRepository, SqlAlchemyOutboxRepository

TOPIC = "arbiter.trigger"
AUTO_CLOSER = ARBITER_NAME
ARBITER = Actor(id=UUID(int=0), name=ARBITER_NAME, department="Система")
FEED_LIMIT = 500


class PoisonTriggerMessage(RuntimeError):
    def __init__(self, message_id: UUID, reason: str):
        super().__init__(reason)
        self.message_id = message_id


@dataclass(frozen=True)
class Trigger:
    """Событие журнала, на которое смотрит арбитр, — ровно то, что записал модуль."""

    event_id: UUID
    event_type: str
    aggregate_id: UUID
    occurred_at: datetime
    details: dict[str, Any]

    def payload(self) -> dict[str, Any]:
        return {
            "event_id": str(self.event_id), "event_type": self.event_type, "aggregate_id": str(self.aggregate_id),
            "occurred_at": self.occurred_at.isoformat(), "details": dict(self.details),
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> Trigger:
        details = payload.get("details") or {}
        if not isinstance(details, dict):
            raise ValueError("details не словарь")
        event_type = str(payload["event_type"] or "").strip()
        if not event_type:
            raise ValueError("нет типа события")
        return cls(
            event_id=UUID(str(payload["event_id"])), event_type=event_type,
            aggregate_id=UUID(str(payload["aggregate_id"])),
            occurred_at=datetime.fromisoformat(str(payload["occurred_at"])), details=details,
        )


@dataclass(frozen=True)
class Subject:
    """О чём задача: проект, КБ и id того, по чему арбитр увидит, что дело сделано."""

    project: str
    item_index: str
    subject_id: UUID | None


def _wall(value: datetime) -> datetime:
    """Московское время без пояса: SQLite отдаёт naive (как записано, по Москве), PostgreSQL — aware."""
    return value.astimezone(MOSCOW).replace(tzinfo=None) if value.tzinfo is not None else value


def _item(value: object) -> str:
    return str(value or "").strip().upper()


# ── О чём событие: читатели модулей (только чтение, в сессии арбитра) ─────


def _issued_techcard(session: Session, trigger: Trigger) -> Subject | None:
    card = SqlAlchemyTechcardRepository(session).get(trigger.aggregate_id)
    return None if card is None else Subject(card.project, card.item_index, card.id)


def _issued_kit(session: Session, trigger: Trigger) -> Subject | None:
    """Проект и КБ — из НАЗНАЧЕНИЯ комплекта «708К.4 · КБ1 · Жгут»; ручной запрос без « · » — без проекта (`project_of`)."""
    request = SqlAlchemyFulfillmentRepository(session).get(trigger.aggregate_id)
    if request is None:
        return None
    _project, _bar, index = kit_key_from_purpose(request.purpose).partition("|")
    return Subject(project_of(request.purpose), index, request.id)


def _good(session: Session, good_id: UUID) -> Subject | None:
    good = SqlAlchemyFinishedGoodsRepository(session).get(good_id)
    return None if good is None else Subject(good.project, good.item_index, good.id)


def _accepted_good(session: Session, trigger: Trigger) -> Subject | None:
    return _good(session, trigger.aggregate_id)


def _handed_good(session: Session, trigger: Trigger) -> Subject | None:
    """Коробка сдана из цеха на склад ГП: позиция ГП — в деталях события (агрегат — коробка)."""
    try:
        good_id = UUID(str(trigger.details.get("finished_good_id") or ""))
    except ValueError:
        return None
    return _good(session, good_id)


# ── Сделано ли дело: признаки по задачам одного вида (пачкой) ─────────────


def _same_item(task_item: str, item_index: str) -> bool:
    """КБ задания цеха «КБ1» или «708К.4.КБ1» — та же, что у позиции ГП в `handoff_box`."""
    item, kb = task_item.upper().replace(" ", ""), item_index.upper().replace(" ", "")
    return bool(kb) and (item == kb or item.endswith(f".{kb}") or item.endswith(f"-{kb}"))


@dataclass(frozen=True)
class Followup:
    """Почему дело по задаче сделано: правило (ключ и текст для журнала) и задание цеха, если по нему."""

    rule: str
    reason: str
    job_id: UUID | None = None
    job: str = ""


@dataclass(frozen=True)
class _Launched:
    id: UUID
    number: str
    project: str  # нормализованный
    item: str
    kit: UUID | None
    card: UUID | None  # техкарта, по которой запущено
    running: bool  # «Запущено» (не выполнено и не отменено)
    at: datetime  # `_wall`
    finished: datetime | None = None  # «Выполнено» — когда (`_wall`); у незакрытого None


def _production_tasks(session: Session, tasks: Sequence[ProjectTask], *earlier: Any) -> list[_Launched]:
    """Не отменённые задания цеха — по комплектам и техкартам задач, все, запущенные не раньше самой старой задачи,
    и подходящие под условия `earlier` (запущенные раньше задач). По времени запуска: первое подошедшее — в журнал."""
    since = min((task.created_at for task in tasks), key=_wall)
    subjects = [task.subject_id for task in tasks if task.subject_id is not None]
    return [
        _Launched(job_id, number, normalize_project_number(project), item, kit, card,
                  status == ProductionStatus.RUNNING.value, _wall(created_at),
                  _wall(finished_at) if finished_at is not None else None)
        for job_id, number, project, item, kit, card, status, created_at, finished_at in session.execute(
            select(ProductionTaskRow.id, ProductionTaskRow.number, ProductionTaskRow.project, ProductionTaskRow.item,
                   ProductionTaskRow.fulfillment_request_id, ProductionTaskRow.techcard_id, ProductionTaskRow.status,
                   ProductionTaskRow.created_at, ProductionTaskRow.finished_at)
            .where(
                ProductionTaskRow.status != ProductionStatus.CANCELLED.value,
                or_(ProductionTaskRow.fulfillment_request_id.in_(subjects), ProductionTaskRow.techcard_id.in_(subjects),
                    ProductionTaskRow.created_at >= since, *earlier),
            )
            .order_by(ProductionTaskRow.created_at, ProductionTaskRow.number)
        )
    ]


def _same_kb(row: _Launched, task: ProjectTask) -> bool:
    return row.project == task.project and _same_item(row.item, task.item_index)


def _launched_after(row: _Launched, task: ProjectTask) -> bool:
    return _same_kb(row, task) and row.at >= _wall(task.created_at)


def _first(
    tasks: Sequence[ProjectTask], rows: Sequence[_Launched],
    rules: Sequence[tuple[str, str, Callable[[_Launched, ProjectTask], bool]]],
) -> dict[UUID, Followup]:
    """По каждой задаче — первое правило (в порядке `rules`) и первое по времени задание, которое его выполняет."""
    done: dict[UUID, Followup] = {}
    for task in tasks:
        for rule, text, holds in rules:
            row = next((row for row in rows if holds(row, task)), None)
            if row is not None:
                done[task.id] = Followup(rule, f"Задание {row.number} {text}", row.id, row.number)
                break
    return done


@dataclass(frozen=True)
class _Kb:
    """Позиция склада ГП по КБ: заказано, принято, набрано в отправки (`shipped`)."""

    ordered: Decimal
    accepted: Decimal
    picked: Decimal


def _kb_goods(session: Session, tasks: Sequence[ProjectTask]) -> dict[tuple[str, str], _Kb]:
    """Позиции ГП по (проект, КБ) задач — одна на КБ (`ux_finished_goods_project_item`); проект сравнивается
    нормализованным, КБ — без регистра и пробелов по краям."""
    wanted = {(task.project, _item(task.item_index)) for task in tasks if task.item_index}
    if not wanted:
        return {}
    found: dict[tuple[str, str], _Kb] = {}
    for project, item_index, ordered, accepted, picked in session.execute(
        select(FinishedGoodRow.project, FinishedGoodRow.item_index, FinishedGoodRow.ordered, FinishedGoodRow.accepted,
               FinishedGoodRow.shipped)
        .where(FinishedGoodRow.item_index.in_({item for _project, item in wanted}
                                              | {item.lower() for _project, item in wanted}))
    ):
        key = (normalize_project_number(project), _item(item_index))
        if key in wanted:
            found[key] = _Kb(Decimal(ordered), Decimal(accepted), Decimal(picked))
    return found


def _kb_made(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """КБ принята на склад ГП целиком (принято не меньше заказанного): планировать и запускать по ней нечего.
    Довыдача или новая ревизия техкарты после этого задачу не держат; дозаказ (растёт «заказано») — снова держит."""
    goods = _kb_goods(session, tasks)
    done: dict[UUID, Followup] = {}
    for task in tasks:
        kb = goods.get((task.project, _item(task.item_index)))
        if kb is not None and kb.ordered > 0 and kb.accepted >= kb.ordered:
            done[task.id] = Followup(
                "kb_made", f"КБ принята на склад ГП целиком: {_count(kb.accepted)} из {_count(kb.ordered)}")
    return done


def _with(*checks: Callable[[Session, Sequence[ProjectTask]], dict[UUID, Followup]]):
    """Несколько признаков «дело сделано» по порядку: у задачи — первый сработавший."""
    def done(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
        found: dict[UUID, Followup] = {}
        left = list(tasks)
        for check in checks:
            if not left:
                break
            found.update(check(session, left))
            left = [task for task in left if task.id not in found]
        return found
    return done


def _launched_for_item(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """«Поставить в план»: запущено задание цеха по этой техкарте (когда угодно) — или по проекту и КБ после её выдачи.

    Задание, запущенное РАНЬШЕ выдачи, считается, только если оно по этой же техкарте (ветка arbiter-close-1210).
    Зависшее «Запущено» по другой (прежней) техкарте или без техкарты новую выдачу не закрывает."""
    rows = _production_tasks(session, tasks)
    return _first(tasks, rows, (
        ("card_job", "запущено по этой техкарте",
         lambda row, task: task.subject_id is not None and row.card == task.subject_id),
        ("job_after", "по КБ запущено после выдачи техкарты", _launched_after),
    ))


def _ran_at_issue(row: _Launched, task: ProjectTask) -> bool:
    """Задание без комплекта по КБ, запущенное до выдачи и выполненное уже после неё: при выдаче оно шло."""
    return (row.kit is None and not row.running and row.finished is not None
            and row.finished >= _wall(task.created_at) and _same_kb(row, task))


def _launched_for_kit(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """«Задание можно запускать»: задание запущено по этому комплекту — или по проекту и КБ после выдачи комплекта —
    или задание по проекту и КБ, запущенное ДО выдачи без комплекта, шло при выдаче (ещё идёт или выполнено после неё;
    владелец: запустили, не дожидаясь комплекта, комплект выдали следом). Задание без комплекта, выполненное ещё до
    выдачи, и задание другого комплекта не считаются: второй комплект — вторая партия (ветка arbiter-close-1210).
    SH-10: раньше правило требовало «ещё идёт», и задача, чьё задание успели закрыть до прохода арбитра, висела всегда."""
    since = min((task.created_at for task in tasks), key=_wall)
    rows = _production_tasks(
        session, tasks,
        and_(ProductionTaskRow.fulfillment_request_id.is_(None),
             or_(ProductionTaskRow.status == ProductionStatus.RUNNING.value, ProductionTaskRow.finished_at >= since)),
    )
    return _first(tasks, rows, (
        ("kit_job", "запущено по этому комплекту",
         lambda row, task: task.subject_id is not None and row.kit == task.subject_id),
        ("job_after", "по КБ запущено после выдачи комплекта", _launched_after),
        ("running_without_kit", "по КБ запущено без комплекта до его выдачи и ещё идёт",
         lambda row, task: row.kit is None and row.running and _same_kb(row, task)),
        ("done_without_kit", "по КБ запущено без комплекта до его выдачи и выполнено после неё", _ran_at_issue),
    ))


# Штуки КБ ложатся в отправку не только при её заведении: упаковкой в неё и объединением с другой (владелец 03.12.2026).
_PIECES_ADDED = "shipping.pieces_added"
_MERGED_IN = "shipping.merged_in"


def _put_in_at(session: Session, shipment_id: UUID, good_id: UUID, seen: frozenset[UUID] = frozenset()) -> datetime | None:
    """Когда штуки КБ последний раз легли в эту отправку: её заведение, упаковка в неё этой КБ, а пришедшие с
    объединённой отправкой — когда легли туда (объединение само штук не упаковывает)."""
    created = session.scalar(select(ShipmentRow.created_at).where(ShipmentRow.id == shipment_id))
    if created is None:
        return None
    times = [created]
    for event_type, occurred_at, details in session.execute(
        select(AuditEventRow.event_type, AuditEventRow.occurred_at, AuditEventRow.details).where(
            AuditEventRow.aggregate_id == shipment_id, AuditEventRow.event_type.in_((_PIECES_ADDED, _MERGED_IN)),
        )
    ):
        details = details if isinstance(details, dict) else {}
        if str(good_id) not in {str(item) for item in details.get("goods") or ()}:
            continue
        if event_type == _PIECES_ADDED:
            times.append(occurred_at)
            continue
        try:
            source = UUID(str(details.get("from_id") or ""))
        except ValueError:
            continue
        if source not in seen and source != shipment_id:
            earlier = _put_in_at(session, source, good_id, seen | {shipment_id})
            if earlier is not None:
                times.append(earlier)
    return max(times, key=_wall)


def _shipment_drawn_up(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """«Оформить отгрузку»: после задачи заведена не отменённая отправка с этой позицией ГП, или её штуки легли после задачи
    в уже существующую — упаковкой в неё или с объединённой (отмена той задачу не открывает)."""
    goods = [task.subject_id for task in tasks if task.subject_id is not None]
    holders: dict[UUID, set[UUID]] = {}
    for good_id, shipment_id in session.execute(
        select(ShipmentLineRow.finished_good_id, ShipmentRow.id)
        .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
        .where(ShipmentLineRow.finished_good_id.in_(goods), ShipmentLineRow.picked > 0,
               ShipmentRow.status != ShipmentStatus.CANCELLED.value)
    ):
        holders.setdefault(good_id, set()).add(shipment_id)
    latest: dict[UUID, datetime] = {}
    # Как до 03.12: не отменённая отправка (заявка) с этой позицией заведена после задачи — менеджер своё сделал,
    # даже если штуки ещё не набраны.
    for good_id, created_at in session.execute(
        select(ShipmentLineRow.finished_good_id, ShipmentRow.created_at)
        .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
        .where(ShipmentLineRow.finished_good_id.in_(goods), ShipmentRow.status != ShipmentStatus.CANCELLED.value)
    ):
        latest[good_id] = max(latest.get(good_id, created_at), created_at, key=_wall)
    for good_id, shipments in holders.items():
        times = [at for shipment_id in shipments if (at := _put_in_at(session, shipment_id, good_id)) is not None]
        if times:
            latest[good_id] = max([*times, *([latest[good_id]] if good_id in latest else [])], key=_wall)
    return {
        task.id: Followup("shipment", "Отправка с этой позицией ГП оформлена после задачи") for task in tasks
        if task.subject_id in latest and _wall(latest[task.subject_id]) >= _wall(task.created_at)
    }


_OPEN_SHIPMENT = (ShipmentStatus.NEW.value, ShipmentStatus.ASSEMBLED.value, ShipmentStatus.PACKED.value)


def _nothing_to_ship(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """«Оформить отгрузку» без дела (SH-10): вся принятая ГП этой позиции уже набрана в отправки (в том числе набором
    в отправку, заведённую до задачи, и отгрузкой целиком) — или открытая заявка на отгрузку с этой позицией ждёт
    набора (менеджер оформил её заранее, набирает склад)."""
    goods = [task.subject_id for task in tasks if task.subject_id is not None]
    if not goods:
        return {}
    picked_all = {
        good_id for good_id, accepted, shipped in session.execute(
            select(FinishedGoodRow.id, FinishedGoodRow.accepted, FinishedGoodRow.shipped)
            .where(FinishedGoodRow.id.in_(goods))
        ) if Decimal(accepted) > 0 and Decimal(shipped) >= Decimal(accepted)
    }
    waiting = dict(session.execute(
        select(ShipmentLineRow.finished_good_id, ShipmentRow.number)
        .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
        .where(ShipmentLineRow.finished_good_id.in_(goods), ShipmentLineRow.requested > ShipmentLineRow.picked,
               ShipmentRow.status.in_(_OPEN_SHIPMENT))
        .order_by(ShipmentRow.created_at)
    ).all())
    done: dict[UUID, Followup] = {}
    for task in tasks:
        if task.subject_id in picked_all:
            done[task.id] = Followup("all_picked", "Вся принятая ГП этой позиции уже в отправках")
        elif task.subject_id in waiting:
            done[task.id] = Followup("awaiting_pick", f"Заявка на отгрузку {waiting[task.subject_id]} ждёт набора этой позиции")
    return done


# ── Правила ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TaskKind:
    key: str
    module: str  # раздел, которому задача: ключ доступа (`require_section`)
    title: str  # к нему дописывается «: <проект> <КБ>»
    done: Callable[[Session, Sequence[ProjectTask]], dict[UUID, Followup]]

    def text(self, project: str, item_index: str) -> str:
        return f"{self.title}: {project} {item_index}".strip()


@dataclass(frozen=True)
class Rule:
    trigger: str  # тип события журнала, который модуль уже пишет
    kind: str
    subject: Callable[[Session, Trigger], Subject | None]


PLAN = TaskKind("plan_item", "production", "Поставить в план", _with(_launched_for_item, _kb_made))
LAUNCH = TaskKind("launch_task", "production", "Задание можно запускать", _with(_launched_for_kit, _kb_made))
SHIP = TaskKind("ship_goods", "shipping", "Оформить отгрузку", _with(_shipment_drawn_up, _nothing_to_ship))
KINDS: dict[str, TaskKind] = {kind.key: kind for kind in (PLAN, LAUNCH, SHIP)}

RULES: tuple[Rule, ...] = (
    Rule("techcards.project_issued", PLAN.key, _issued_techcard),  # техкарта выдана → планированию
    Rule("fulfillment.issued", LAUNCH.key, _issued_kit),  # комплект выдан в цех → задание можно запускать
    Rule("shipping.good_accepted", SHIP.key, _accepted_good),  # ГП принята складом → отгрузке
    Rule("production.box_handed_to_finished_goods", SHIP.key, _handed_good),  # ГП сдана из цеха → отгрузке
)
RULE_BY_TRIGGER: dict[str, Rule] = {rule.trigger: rule for rule in RULES}


# ── Цеховые уведомления: коробка сдана / возвращена ────────

SHOP_NOTICE_KIND = "production"
TAKEABLE = frozenset(status.value for status in TAKEABLE_BOX)


@dataclass(frozen=True)
class Notice:
    """Одно письмо в «Уведомления» портала: кому (id пользователя), заголовок, текст и номер коробки."""

    user_id: UUID
    title: str
    body: str
    reference: str


def _count(value: object) -> str:
    return f"{value.normalize():f}" if hasattr(value, "normalize") else str(value)


def _box_of(session: Session, trigger: Trigger) -> ProductionBoxRow | None:
    """Коробка события: сдача пишет id коробки в детали (агрегат — выработка), остальные — агрегат."""
    raw = trigger.details.get("box_id") or trigger.aggregate_id
    try:
        return session.get(ProductionBoxRow, UUID(str(raw)))
    except ValueError:
        return None


def _route_names(session: Session) -> dict[str, str]:
    """Код операции → русское название по маршрутам выданных техкарт (так же, как в карточке сотрудника)."""
    names: dict[str, str] = {}
    for card in SqlAlchemyTechcardRepository(session).list():
        if card.status is not TechcardStatus.ISSUED:
            continue
        for step in route_from_document(card.document):
            if step.code and step.stage:
                names.setdefault(step.code, stage_name(step.stage))
    return names


def _ready_notice(session: Session, trigger: Trigger) -> list[Notice]:
    """Сдана коробка → монтажникам операций, которые берут её на вход: можно начинать. Коробку последней операции
    на вход не берёт никто — по ней писем нет, она в очереди ОТК."""
    box = _box_of(session, trigger)
    if box is None or not box.number or box.status not in TAKEABLE:
        return []  # коробку уже вернули или израсходовали — ждать нечего (и старые события журнала не будят людей)
    notices: list[Notice] = []
    seen: set[UUID] = set()
    names: dict[str, str] | None = None
    for stage, code, number, operator_id in session.execute(
        select(ProductionOperationRow.stage, ProductionOperationRow.code, ProductionTaskRow.number, ProductionOperationOperatorRow.operator_id)
        .join(ProductionOperationInputRow, ProductionOperationInputRow.operation_id == ProductionOperationRow.id)
        .join(ProductionTaskRow, ProductionTaskRow.id == ProductionOperationRow.task_id)
        .join(ProductionOperationOperatorRow, ProductionOperationOperatorRow.operation_id == ProductionOperationRow.id)
        .where(ProductionOperationInputRow.input_operation_id == box.operation_id)
        .order_by(ProductionOperationRow.position, ProductionOperationOperatorRow.position)
    ):
        if operator_id in seen:  # человек на двух операциях, питаемых коробкой, — одно письмо
            continue
        seen.add(operator_id)
        if names is None:
            names = _route_names(session)
        stage = names.get(code) or stage_name(stage)  # название, не код операции
        body = f"Можно начинать: {number} {stage} — пришла коробка {box.number} ({_count(box.quantity)} шт)"
        notices.append(Notice(operator_id, "Можно начинать", body, box.number))
    return notices


def _returned_notice(session: Session, trigger: Trigger) -> list[Notice]:
    """Возвращена коробка → её монтажнику: причина."""
    box = _box_of(session, trigger)
    if box is None or not box.number or box.status != BoxStatus.RETURNED.value:
        return []
    reason = str(trigger.details.get("reason") or box.return_reason or "").strip()
    return [Notice(box.operator_id, "Коробка возвращена", f"Коробка {box.number} возвращена: {reason}", box.number)]


# тип события журнала → кому и что сообщить; модули пишут эти события сами (production/execution.py)
NOTICES: dict[str, Callable[[Session, Trigger], list[Notice]]] = {
    "production.output_recorded": _ready_notice,  # монтажник сдал коробку — следующим можно начинать
    "production.box_corrected": _ready_notice,  # исправил возвращённую — снова годится (последняя — снова у ОТК)
    "production.box_confirmed": _ready_notice,  # подтверждение мастером — до 13.10, события старого журнала
    "production.box_returned": _returned_notice,
}


def notify_trigger(session: Session, trigger: Trigger) -> int:
    """Уведомления по событию (добавлены в сессию, не зафиксированы); сколько поставлено. Повтор события — 0."""
    notice_for = NOTICES.get(trigger.event_type)
    if notice_for is None:
        return 0
    outbox = SqlAlchemyOutboxRepository(session)
    sent = 0
    for notice in notice_for(session, trigger):
        sent += publish_notification(outbox, notification_requested(
            key=f"arbiter:{trigger.event_id}:{notice.user_id}", now=trigger.occurred_at, title=notice.title,
            body=notice.body, kind=SHOP_NOTICE_KIND, reference=notice.reference, user_ids=(notice.user_id,),
        ))
        session.flush()
    return sent


# ── Ход арбитра ──────────────────────────────────────────────────────────


def feed_triggers(now: datetime, sessions: sessionmaker[Session], *, limit: int = FEED_LIMIT) -> int:
    """События журнала с типом из правил, которых ещё нет в outbox, — в очередь арбитра; сколько поставлено.

    Время сообщения — время события (`now` — подпись таймера воркера): очередь разбирается в порядке событий, и из двух
    приёмок одной КБ задачу ставит первая."""
    with sessions() as session:
        queued = exists().where(OutboxMessageRow.id == AuditEventRow.id)
        rows = list(session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type.in_((*RULE_BY_TRIGGER, *NOTICES)), ~queued)
            .order_by(AuditEventRow.occurred_at, AuditEventRow.id)
            .limit(limit)
        ))
        for row in rows:
            trigger = Trigger(row.id, row.event_type, row.aggregate_id, row.occurred_at, dict(row.details or {}))
            session.add(OutboxMessageRow(
                id=row.id, topic=TOPIC, idempotency_key=f"{TOPIC}:{row.id}", created_at=row.occurred_at,
                payload=trigger.payload(), attempt_count=0,
            ))
        if rows:
            session.commit()
        return len(rows)


def apply_trigger(session: Session, trigger: Trigger) -> ProjectTask | None:
    """Правило события → новая задача (добавлена в сессию, не зафиксирована) или None, если ставить нечего."""
    rule = RULE_BY_TRIGGER.get(trigger.event_type)
    if rule is None:
        return None
    kind = KINDS[rule.kind]
    tasks = SqlAlchemyProjectTaskRepository(session)
    if tasks.by_source(kind.key, trigger.event_id) is not None:
        return None
    subject = rule.subject(session, trigger)
    project = normalize_project_number(subject.project) if subject is not None else ""
    if subject is None or not project:
        return None
    item_index = _item(subject.item_index)
    if tasks.open_for(kind.key, project, item_index) is not None:
        return None
    task = ProjectTask.create(
        project=project, item_index=item_index, module=kind.module, kind=kind.key,
        title=kind.text(project, item_index), source_event_id=trigger.event_id, source_type=trigger.event_type,
        subject_id=subject.subject_id, created_at=trigger.occurred_at,
    )
    if task.id in kind.done(session, [task]):
        return None
    tasks.add(task)
    return task


@dataclass(frozen=True)
class Dispatched:
    message_id: UUID
    task: ProjectTask | None


def dispatch_next_trigger(now: datetime, sessions: sessionmaker[Session]) -> Dispatched | None:
    """Одно сообщение очереди арбитра: задача и отметка «обработано» — в одной транзакции."""
    with sessions() as session:
        outbox = SqlAlchemyOutboxRepository(session)
        message = outbox.next_unpublished(TOPIC, now)
        if message is None:
            return None
        try:
            trigger = Trigger.from_payload(message.payload)
            task = apply_trigger(session, trigger)
            notify_trigger(session, trigger)
        except (KeyError, TypeError, ValueError) as error:  # a broken payload; ProjectTaskError is a ValueError too
            session.rollback()
            reason = f"Некорректное событие арбитра: {error}"
            outbox.mark_failed(message.id, now, reason, max_attempts=1)
            session.commit()
            raise PoisonTriggerMessage(message.id, reason) from error
        outbox.mark_published(message.id, now)
        session.commit()
        return Dispatched(message.id, task)


def followed_up(session: Session) -> list[tuple[ProjectTask, Followup]]:
    """Открытые задачи, дело по которым уже сделано, и почему (только чтение). Задачу, которую администратор открыл
    заново после закрытия арбитром (событие журнала), арбитр больше не закрывает — её закрывают руками."""
    by_kind: dict[str, list[ProjectTask]] = {}
    for task in SqlAlchemyProjectTaskRepository(session).open_of_kinds(tuple(KINDS)):
        by_kind.setdefault(task.kind, []).append(task)
    if not by_kind:
        return []
    reopened = set(session.scalars(select(AuditEventRow.aggregate_id).where(
        AuditEventRow.event_type == TASK_REOPENED_EVENT,
        AuditEventRow.aggregate_id.in_([task.id for tasks in by_kind.values() for task in tasks]),
    )))
    found: list[tuple[ProjectTask, Followup]] = []
    for key, tasks in by_kind.items():
        live = [task for task in tasks if task.id not in reopened]
        if live:
            done = KINDS[key].done(session, live)
            found.extend((task, done[task.id]) for task in live if task.id in done)
    return found


def close_followed_up(now: datetime, sessions: sessionmaker[Session]) -> int:
    """Открытые задачи, дело по которым уже сделано, закрывает арбитр; сколько закрыто. Каждое закрытие — событие
    журнала: кто (арбитр), по какому правилу и какое задание цеха (отправка) его выполнило. Id события — от id задачи:
    задача закрывается арбитром не больше одного раза (открытую заново он не трогает), гонка двух проходов упрётся в
    первичный ключ журнала."""
    with sessions() as session:
        repository = SqlAlchemyProjectTaskRepository(session)
        audit = SqlAlchemyAuditRepository(session)
        closed = 0
        for task, why in followed_up(session):
            repository.save(task.close(now, AUTO_CLOSER))
            audit.add(AuditEvent(
                id=uuid5(task.id, "arbiter-close"), aggregate_id=task.id, event_type=TASK_CLOSED_EVENT,
                actor=ARBITER, occurred_at=now,
                details={
                    "kind": task.kind, "project": task.project, "item_index": task.item_index,
                    "rule": why.rule, "reason": why.reason,
                    **({"job": why.job, "job_id": str(why.job_id)} if why.job_id is not None else {}),
                },
            ))
            closed += 1
        if closed:
            session.commit()
        return closed


# ── Команда: что арбитр закроет (прогон на копии базы перед выпуском) ─────


def preview(sessions: sessionmaker[Session]) -> str:
    """Открытые задачи, которые закроет следующий проход арбитра, с правилом — текст отчёта (только чтение)."""
    with sessions() as session:
        found = followed_up(session)
    lines = [f"Закроет арбитр: {len(found)}"]
    by_rule: dict[tuple[str, str], int] = {}
    for task, why in found:
        by_rule[(task.kind, why.rule)] = by_rule.get((task.kind, why.rule), 0) + 1
    lines += [f"  {kind} · {rule}: {count}" for (kind, rule), count in sorted(by_rule.items())]
    lines += [
        f"{task.id} | {task.created_at:%d.%m.%Y} | {task.title} | {why.rule} | {why.reason}"
        for task, why in sorted(found, key=lambda pair: (_wall(pair[0].created_at), str(pair[0].id)))
    ]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m app.workflows.arbiter --dry-run` — список задач, которые арбитр закроет; `--apply` — закрыть их сейчас
    (то же, что проход воркера: событие журнала на каждую, открыть заново может администратор)."""
    import argparse
    import os
    import sys

    from app.shared.clock import moscow_now

    parser = argparse.ArgumentParser(description="Закрыть задачи, дело по которым сделано. Сначала --dry-run.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="только показать, что будет закрыто")
    mode.add_argument("--apply", action="store_true", help="закрыть (с событием журнала на каждую задачу)")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from app.database import build_engine

    engine = build_engine(url)
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        print(preview(sessions))
        if args.apply:
            print(f"Закрыто: {close_followed_up(moscow_now(), sessions)}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
