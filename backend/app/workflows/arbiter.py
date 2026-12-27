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
   «Поставить в план»; запущен весь тираж КБ → «Задание можно запускать» (`_launched_for_kit`); отправка с этой позицией
   ГП оформлена → «Оформить отгрузку».
   Дело закрыто и тогда, когда делать уже нечего (SH-10, 18.12.2026: в карточке висело 114 задач): КБ принята на склад
   ГП целиком → план и запуск; вся принятая ГП КБ уже набрана в отправки или весь остаток ждёт набора в открытых
   заявках → отгрузка. Эти правила обратимы без нового события (отмена заявки, откат приёмки или отгрузки, дозаказ):
   закрытую ими задачу проход открывает заново, когда условие пропало (`reopen_candidates`, своё событие журнала —
   не «открыто человеком», от автозакрытия не защищает). Каждое закрытие пишет событие журнала с правилом и заданием. Остальное закрывают руками
   (POST /api/project-tasks/{id}/close); ошибочное закрытие плана/запуска администратор отменяет (…/reopen).

Цеховые уведомления (`NOTICES`) идут тем же ходом, но вместо задачи кладут в outbox `notification.requested` по одному
сообщению на человека и событие (ключ — id события и id человека, повтор ничего не добавляет): коробка сдана (или
исправлена) → монтажникам операций, которые её берут на вход (подтверждения мастером нет с 13.10 — коробку последней
операции проверяет ОТК, её на вход никто не берёт); возвращена ОТК → сдавшему.

Этапы закупки и приёмки остаются в `procurement_stage` / `receipt_stage` — арбитр их не дублирует.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid5

from sqlalchemy import and_, exists, not_, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentStatus, project_of
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow, SqlAlchemyFulfillmentRepository
from app.modules.operations.domain import (
    ARBITER_NAME,
    TASK_CLOSED_EVENT,
    TASK_REOPENED_EVENT,
    ProjectTask,
    ProjectTaskError,
    ProjectTaskStatus,
)
from app.modules.operations.infrastructure import ProjectTaskRow, SqlAlchemyProjectTaskRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionOperationInputRow,
    ProductionOperationOperatorRow,
    ProductionOperationRow,
    ProductionTaskRow,
    SqlAlchemyQcRepository,
    SqlAlchemyQcReviewRepository,
)
from app.modules.production.launchable import kb_runs, launch_facts, net_launched, route_from_document, stage_name
from app.modules.production.plan import kit_key_from_purpose, kit_stage_key, normalize_project_number
from app.modules.production.traceability import TAKEABLE_BOX, BoxStatus
from app.modules.shipping.domain import ShipmentStatus
from app.modules.shipping.infrastructure import (
    FinishedGoodRow,
    ShipmentLineRow,
    ShipmentRow,
    SqlAlchemyFinishedGoodsRepository,
)
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository
from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
from app.modules.techcards.project_cards import TechcardStatus
from app.shared.clock import SHOP_TZ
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
    """Время цеха без пояса: SQLite отдаёт naive (как записано, по времени цеха), PostgreSQL — aware."""
    return value.astimezone(SHOP_TZ).replace(tzinfo=None) if value.tzinfo is not None else value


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


def _kit_issued_by_portions(session: Session, trigger: Trigger) -> Subject | None:
    """Выдана порция («Выдать на N шт»): то же, что «комплект выдан», — когда с ней ушла последняя штука КБ. Сколько выдано
    и сколько в КБ, говорит само событие (`after`, `kb_quantity`), а не заявка сейчас: при разборе с опозданием сигнал
    всё равно даёт последняя порция. «Закрыть остаток» и «сдано больше, чем выдано» — не выдача, сигнала не дают."""
    issued, whole = trigger.details.get("after"), trigger.details.get("kb_quantity")
    if not isinstance(issued, int) or not isinstance(whole, int) or issued < whole:
        return None
    return _issued_kit(session, trigger)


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


@dataclass(frozen=True)
class _BoardJob:
    """Поля задания, по которым доска считает «уже запущено» (`launchable.launched_quantity`)."""

    id: UUID
    project: str
    item: str
    status: ProductionStatus
    quantity: int
    finished_short: int


# Основная заявка, по которой выдавать больше нечего, и слова об остатке в тексте задачи «Задание можно запускать».
_HANDED_OUT = (FulfillmentStatus.ISSUED.value, FulfillmentStatus.RETURNED.value, FulfillmentStatus.DONE.value)
KIT_OUT = " выдана полностью"
REST = " — осталось запустить "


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
    """Позиции ГП по (проект, КБ) задач — одна на КБ (`ux_finished_goods_project_item`). Проект с обеих сторон —
    `normalize_project_number` (у позиции — её `project_key`, у строк мимо ORM без ключа — по `project`), КБ — `_item`:
    «708K.4 кб1» в задаче и «708К.4 КБ1» у позиции — одна КБ, а не тихий пропуск."""
    wanted = {(normalize_project_number(task.project), _item(task.item_index)) for task in tasks if task.item_index}
    if not wanted:
        return {}
    found: dict[tuple[str, str], _Kb] = {}
    for project, item_index, ordered, accepted, picked in session.execute(
        select(FinishedGoodRow.project, FinishedGoodRow.item_index, FinishedGoodRow.ordered, FinishedGoodRow.accepted,
               FinishedGoodRow.shipped)
        .where(or_(FinishedGoodRow.project_key.in_(sorted({project for project, _item_index in wanted})),
                   FinishedGoodRow.project_key.is_(None)))
    ):
        key = (normalize_project_number(project), _item(item_index))
        if key in wanted:
            found[key] = _Kb(Decimal(ordered), Decimal(accepted), Decimal(picked))
    return found


def _kb_made(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """КБ принята на склад ГП целиком (принято не меньше заказанного): планировать и запускать по ней нечего. Правило
    стоит только у «Поставить в план» и «Задание можно запускать» (других видов задач у арбитра нет); дозаказ (растёт
    «заказано») или откат приёмки делают его ложным — закрытую им задачу арбитр открывает заново (`reopen_candidates`)."""
    goods = _kb_goods(session, tasks)
    done: dict[UUID, Followup] = {}
    for task in tasks:
        kb = goods.get((normalize_project_number(task.project), _item(task.item_index)))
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


@dataclass(frozen=True)
class _KbRun:
    """Тираж КБ, сколько из него запущено и что об этом можно сказать в тексте задачи."""

    need: int
    launched: int
    last: _Launched | None  # задание, с которым запущен весь тираж
    said: str  # начало слов об остатке; пусто — комплект ещё не выдан весь, об остатке не говорим

    @property
    def rest(self) -> int:
        return max(self.need - self.launched, 0)


def _runs_of(session: Session, tasks: Sequence[ProjectTask]) -> dict[str, int]:
    """Тиражи КБ задач — `launchable.kb_runs`, то же число, что у доски и предела запуска (`check_kb_run`)."""
    kitsets = list(SqlAlchemyKitsetRepository(session).for_projects({task.project for task in tasks}).values())
    runs = kb_runs((), kitsets)
    missing = {task.project for task in tasks if kit_stage_key(task.project, task.item_index) not in runs}
    if missing:  # тиража в наборе нет — партия выданной ЭТК; документы читаются только у таких проектов
        cards = SqlAlchemyTechcardRepository(session)
        runs = kb_runs([card for project in sorted(missing) for card in cards.for_project(project)
                        if card.status is TechcardStatus.ISSUED], kitsets)
    return runs


def _kb_launches(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, _KbRun]:
    """Задача → тираж её КБ и запущенное. Тираж и запущенное — как на доске (`_runs_of`, `launchable.launched_quantity`):
    задача не зовёт запускать то, в чём запуск откажет, и не молчит об остатке, который доска показывает. У КБ без тиража
    — количество живой основной заявки (она у КБ одна, `uq_fulfillment_requests_live_kit`) вместе с подтверждённым
    перевыпуском, и считаются ещё задания по самой заявке. Нет ни того, ни другого — задачи в ответе нет."""
    tasks = [task for task in tasks if task.item_index]
    if not tasks:
        return {}
    keys = {task.id: kit_key(f"{task.project} · {task.item_index}") for task in tasks}
    kits = {
        (row.project_key, row.item_index): row for row in session.execute(
            select(FulfillmentRequestRow.id, FulfillmentRequestRow.project_key, FulfillmentRequestRow.item_index,
                   FulfillmentRequestRow.status, FulfillmentRequestRow.kb_quantity, FulfillmentRequestRow.pieces_waived,
                   FulfillmentRequestRow.pieces_issued, FulfillmentRequestRow.remainder_closed_kb)
            .where(FulfillmentRequestRow.project_key.in_({key[0] for key in keys.values() if key is not None}),
                   FulfillmentRequestRow.kind == FulfillmentKind.MAIN.value,
                   FulfillmentRequestRow.status != FulfillmentStatus.CANCELLED.value)
        )
    }
    runs = _runs_of(session, tasks)
    wanted = {normalize_project_number(task.project) for task in tasks}
    spelled = [project for project in session.scalars(select(ProductionTaskRow.project).distinct())
               if normalize_project_number(project) in wanted]
    jobs = [
        (_Launched(job_id, number, normalize_project_number(project), item, kit, card,
                   status == ProductionStatus.RUNNING.value, _wall(created_at)),
         _BoardJob(job_id, project, item, ProductionStatus(status), quantity, short or 0))
        for job_id, number, project, item, kit, card, status, created_at, quantity, short in session.execute(
            select(ProductionTaskRow.id, ProductionTaskRow.number, ProductionTaskRow.project, ProductionTaskRow.item,
                   ProductionTaskRow.fulfillment_request_id, ProductionTaskRow.techcard_id, ProductionTaskRow.status,
                   ProductionTaskRow.created_at, ProductionTaskRow.quantity, ProductionTaskRow.finished_short)
            .where(ProductionTaskRow.status != ProductionStatus.CANCELLED.value,
                   or_(ProductionTaskRow.project.in_(spelled),
                       ProductionTaskRow.fulfillment_request_id.in_([kit.id for kit in kits.values()])))
            .order_by(ProductionTaskRow.created_at, ProductionTaskRow.number)
        )
    ]
    facts = launch_facts(SimpleNamespace(
        qc=SqlAlchemyQcRepository(session), qc_reviews=SqlAlchemyQcReviewRepository(session),
        goods=SqlAlchemyFinishedGoodsRepository(session)), [job for _row, job in jobs])
    found: dict[UUID, _KbRun] = {}
    for task in tasks:
        kb, kit = kit_stage_key(task.project, task.item_index), kits.get(keys[task.id])
        issued_for = kit.kb_quantity + kit.pieces_waived if kit is not None and kit.kb_quantity is not None else None
        need = runs.get(kb, issued_for)
        if need is None:
            continue
        own = [(row, job) for row, job in jobs if (
            kit_stage_key(job.project, job.item) == kb if kb in runs else kit is not None and row.kit == kit.id or _same_kb(row, task))]

        def launched_by(count: int) -> int:
            return net_launched([job for _row, job in own[:count]], facts.lost, facts.stocked.get(kb, 0))

        launched = launched_by(len(own))
        last = next((own[count - 1][0] for count in range(1, len(own) + 1) if launched_by(count) >= need), None) if launched >= need else None
        if kit is not None and kit.status not in _HANDED_OUT:
            said = ""
        elif issued_for is not None and issued_for >= need and kit.pieces_issued >= kit.kb_quantity \
                and kit.remainder_closed_kb is None:
            said = KIT_OUT + REST
        else:  # выдано не на весь тираж или не видно, на сколько: про «полностью» не говорим
            said = REST
        found[task.id] = _KbRun(need, launched, last, said)
    return found


def _rest_to_launch(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, str]:
    """Продолжение текста задачи, когда комплект выдан, а запущен не весь тираж: сколько штук осталось."""
    return {task_id: f"{run.said}{run.rest} шт" for task_id, run in _kb_launches(session, tasks).items() if run.said and run.rest}


def _ran_at_issue(row: _Launched, task: ProjectTask) -> bool:
    """Задание без комплекта по КБ, запущенное до выдачи и выполненное уже после неё: при выдаче оно шло.

    Связи «задача → задание» в данных нет: задача запуска знает только комплект (`subject_id`), а у задания без
    комплекта его нет. Поэтому правило берёт задание той же КБ, которое шло в момент выдачи, — другая партия той же
    КБ, шедшая в тот же момент, тоже подойдёт (сказано в PR)."""
    return (row.kit is None and not row.running and row.finished is not None
            and row.finished >= _wall(task.created_at) and _same_kb(row, task))


def _launched_for_kit(session: Session, tasks: Sequence[ProjectTask]) -> dict[UUID, Followup]:
    """«Задание можно запускать»: запущен весь тираж КБ (`_kb_launches`) — одинаково для КБ, выданной целиком и порциями;
    задание на часть тиража задачу не закрывает и новой не мешает (решение 27.12.2026).

    У КБ без тиража и без количества в заявке сравнивать не с чем, для неё — прежние признаки по одному
    заданию: запущено по этому комплекту — или по проекту и КБ после выдачи комплекта — или задание по проекту и КБ,
    запущенное ДО выдачи без комплекта, шло при выдаче (ещё идёт или выполнено после неё;
    владелец: запустили, не дожидаясь комплекта, комплект выдали следом). Задание без комплекта, выполненное ещё до
    выдачи, и задание другого комплекта не считаются: второй комплект — вторая партия (ветка arbiter-close-1210).
    SH-10: раньше правило требовало «ещё идёт», и задача, чьё задание успели закрыть до прохода арбитра, висела всегда."""
    runs = _kb_launches(session, tasks)
    done = {
        task_id: Followup("run_launched", f"По КБ запущено {run.launched} шт из {run.need}, последним — задание {run.last.number}",
                          run.last.id, run.last.number)
        for task_id, run in runs.items() if run.last is not None
    }
    tasks = [task for task in tasks if task.id not in runs]
    if not tasks:
        return done
    since = min((task.created_at for task in tasks), key=_wall)
    rows = _production_tasks(
        session, tasks,
        and_(ProductionTaskRow.fulfillment_request_id.is_(None),
             or_(ProductionTaskRow.status == ProductionStatus.RUNNING.value, ProductionTaskRow.finished_at >= since)),
    )
    return done | _first(tasks, rows, (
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
    """«Оформить отгрузку» без дела (SH-10). Остаток позиции на складе ГП — принято минус набрано в отправки
    (`accepted − shipped`):
    - остатка нет — вся принятая ГП уже в отправках (`all_picked`), в том числе набором в отправку, заведённую до задачи;
    - остаток целиком покрыт открытыми заявками (Новая/Собрана/Упакована) этой позиции, ждущими набора:
      `accepted − shipped ≤ Σ(requested − picked)` (`awaiting_pick`) — менеджер всё оформил, набирает склад. Заявка на
      2 при остатке 8 не закрывает: 6 штук никто не оформил. Отменённые и отгруженные заявки не считаются.
    В причине — номера ждущих заявок в порядке заведения (время, затем номер)."""
    goods = [task.subject_id for task in tasks if task.subject_id is not None]
    if not goods:
        return {}
    stock = {
        good_id: (Decimal(accepted), Decimal(shipped)) for good_id, accepted, shipped in session.execute(
            select(FinishedGoodRow.id, FinishedGoodRow.accepted, FinishedGoodRow.shipped).where(FinishedGoodRow.id.in_(goods))
        )
    }
    waiting: dict[UUID, Decimal] = {}
    numbers: dict[UUID, list[str]] = {}
    for good_id, number, requested, picked in session.execute(
        select(ShipmentLineRow.finished_good_id, ShipmentRow.number, ShipmentLineRow.requested, ShipmentLineRow.picked)
        .join(ShipmentRow, ShipmentRow.id == ShipmentLineRow.shipment_id)
        .where(ShipmentLineRow.finished_good_id.in_(goods), ShipmentRow.status.in_(_OPEN_SHIPMENT))
        .order_by(ShipmentRow.created_at, ShipmentRow.number, ShipmentLineRow.id)
    ):
        left = Decimal(requested) - Decimal(picked)
        if left > 0:
            waiting[good_id] = waiting.get(good_id, Decimal("0")) + left
            if number not in numbers.setdefault(good_id, []):
                numbers[good_id].append(number)
    done: dict[UUID, Followup] = {}
    for task in tasks:
        accepted, shipped = stock.get(task.subject_id, (Decimal("0"), Decimal("0")))
        if accepted <= 0:
            continue
        rest = accepted - shipped
        if rest <= 0:
            done[task.id] = Followup("all_picked", "Вся принятая ГП этой позиции уже в отправках")
        elif waiting.get(task.subject_id, Decimal("0")) >= rest:
            done[task.id] = Followup(
                "awaiting_pick",
                f"Остаток {_count(rest)} ждёт набора в открытых заявках: {', '.join(numbers[task.subject_id])}")
    return done


# ── Правила ──────────────────────────────────────────────────────────────


def _names_rest(title: str, text: str) -> bool:
    """Текст задачи дописан остатком: «<text> выдана полностью — осталось запустить 15 шт» или без «выдана полностью»."""
    return title.startswith(text) and title[len(text):].removeprefix(KIT_OUT).startswith(REST)


@dataclass(frozen=True)
class TaskKind:
    key: str
    module: str  # раздел, которому задача: ключ доступа (`require_section`)
    title: str  # к нему дописывается «: <проект> <КБ>»
    done: Callable[[Session, Sequence[ProjectTask]], dict[UUID, Followup]]
    rest: Callable[[Session, Sequence[ProjectTask]], dict[UUID, str]] | None = None  # что дописать к тексту: сколько осталось

    def text(self, project: str, item_index: str) -> str:
        return f"{self.title}: {project} {item_index}".strip()

    def moved_text(self, title: str, item_index: str, old: str, new: str) -> str:
        """Текст задачи после смены номера проекта; написанный не арбитром остаётся как есть."""
        text = self.text(old, item_index)
        return self.text(new, item_index) + title[len(text):] if title == text or _names_rest(title, text) else title


@dataclass(frozen=True)
class Rule:
    trigger: str  # тип события журнала, который модуль уже пишет
    kind: str
    subject: Callable[[Session, Trigger], Subject | None]
    since: datetime | None = None  # события раньше этого момента правило не разбирает


PLAN = TaskKind("plan_item", "production", "Поставить в план", _with(_launched_for_item, _kb_made))
LAUNCH = TaskKind("launch_task", "production", "Задание можно запускать", _with(_launched_for_kit, _kb_made),
                  _rest_to_launch)
SHIP = TaskKind("ship_goods", "shipping", "Оформить отгрузку", _with(_shipment_drawn_up, _nothing_to_ship))
KINDS: dict[str, TaskKind] = {kind.key: kind for kind in (PLAN, LAUNCH, SHIP)}

# Правило появилось позже событий: events older than the rule are not replayed. По порциям, выданным до него, цех уже
# отработал — задачи по ним были бы пустыми (прогон на копии базы 27.12.2026).
PORTIONS_SINCE = datetime(2026, 12, 27, tzinfo=SHOP_TZ)
RULES: tuple[Rule, ...] = (
    Rule("techcards.project_issued", PLAN.key, _issued_techcard),  # техкарта выдана → планированию
    Rule("fulfillment.issued", LAUNCH.key, _issued_kit),  # комплект выдан в цех → задание можно запускать
    Rule("fulfillment.issued_portion", LAUNCH.key, _kit_issued_by_portions, since=PORTIONS_SINCE),  # …последней порцией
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
    """События журнала с типом из правил, которых ещё нет в outbox, — в очередь арбитра; сколько поставлено. События
    старше своего правила (`Rule.since`) в очередь не идут.

    Время сообщения — время события (`now` — подпись таймера воркера): очередь разбирается в порядке событий, и из двух
    приёмок одной КБ задачу ставит первая."""
    with sessions() as session:
        queued = exists().where(OutboxMessageRow.id == AuditEventRow.id)
        too_old = [and_(AuditEventRow.event_type == rule.trigger, AuditEventRow.occurred_at < rule.since)
                   for rule in RULES if rule.since is not None]
        rows = list(session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type.in_((*RULE_BY_TRIGGER, *NOTICES)), ~queued, *map(not_, too_old))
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
    if kind.rest is not None:
        task = replace(task, title=task.title + kind.rest(session, [task]).get(task.id, ""))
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


def followed_up(session: Session, only_rule: str | None = None) -> list[tuple[ProjectTask, Followup]]:
    """Открытые задачи, дело по которым уже сделано, и почему (только чтение). Задачу, которую ЧЕЛОВЕК открыл заново
    после закрытия арбитром (`TASK_REOPENED_EVENT`), арбитр больше не закрывает — её закрывают руками; открытие самим
    арбитром (`REOPENED_BY_RULE_EVENT`) такой защиты не даёт. `only_rule` — только задачи этого правила."""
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
    return [(task, why) for task, why in found if only_rule is None or why.rule == only_rule]


# Правила «делать нечего», которые могут стать ложными без нового события (отмена заявки или отправки, откат
# отгрузки или приёмки, дозаказ): закрытую ими задачу арбитр сам открывает заново, когда условие пропало.
REVERSIBLE_RULES = frozenset({"all_picked", "awaiting_pick", "kb_made"})
REOPENED_BY_RULE_EVENT = "operations.project_task_reopened_by_rule"


def reopen_candidates(session: Session, only_rule: str | None = None) -> list[tuple[ProjectTask, str]]:
    """Закрытые арбитром по обратимому правилу задачи, у которых условие правила (и любого другого правила их вида)
    больше не выполняется, — с правилом, которым их закрыли (только чтение).

    Скан ограничен: задачи «закрыта арбитром» своих видов → последнее закрытие журнала по правилу из
    `REVERSIBLE_RULES` → у «Оформить отгрузку» позиция ещё не уехала целиком (отгружено < заказано или набрано < принято)."""
    ids = list(session.scalars(select(ProjectTaskRow.id).where(
        ProjectTaskRow.status == ProjectTaskStatus.DONE.value, ProjectTaskRow.closed_by == AUTO_CLOSER,
        ProjectTaskRow.kind.in_(tuple(KINDS)),
    )))
    if not ids:
        return []
    last: dict[UUID, tuple[datetime, str]] = {}
    for task_id, occurred_at, details in session.execute(
        select(AuditEventRow.aggregate_id, AuditEventRow.occurred_at, AuditEventRow.details).where(
            AuditEventRow.event_type == TASK_CLOSED_EVENT, AuditEventRow.actor_name == AUTO_CLOSER,
            AuditEventRow.aggregate_id.in_(ids),
        )
    ):
        rule = str((details or {}).get("rule") or "")
        if task_id not in last or _wall(occurred_at) >= _wall(last[task_id][0]):
            last[task_id] = (occurred_at, rule)
    rules = {task_id: rule for task_id, (_at, rule) in last.items()
             if rule in REVERSIBLE_RULES and (only_rule is None or rule == only_rule)}
    if not rules:
        return []
    repository = SqlAlchemyProjectTaskRepository(session)
    tasks = [task for task_id in rules if (task := repository.get(task_id)) is not None]
    gone = set(session.scalars(select(FinishedGoodRow.id).where(
        FinishedGoodRow.id.in_([task.subject_id for task in tasks if task.kind == SHIP.key and task.subject_id]),
        FinishedGoodRow.ordered > 0, FinishedGoodRow.sent >= FinishedGoodRow.ordered,
        FinishedGoodRow.shipped >= FinishedGoodRow.accepted,
    )))
    by_kind: dict[str, list[ProjectTask]] = {}
    for task in tasks:
        if not (task.kind == SHIP.key and task.subject_id in gone):
            by_kind.setdefault(task.kind, []).append(task)
    found: list[tuple[ProjectTask, str]] = []
    for key, group in by_kind.items():
        # Почти все закрытые здесь КБ по-прежнему приняты целиком, и список только растёт: сначала дешёвый признак, а тиражи,
        # карточки проектов и задания читаются лишь для остальных. Ответ тот же — `done` и так включает `_kb_made`.
        made = _kb_made(session, group) if key in (PLAN.key, LAUNCH.key) else {}
        done = made | KINDS[key].done(session, [task for task in group if task.id not in made])
        found.extend((task, rules[task.id]) for task in group if task.id not in done)
    return found


@dataclass(frozen=True)
class PassPlan:
    """Что сделает проход арбитра: закрыть (задача, почему), открыть заново (задача, правило закрытия) и поправить в
    тексте открытой задачи, сколько осталось запустить (задача, новый текст)."""

    close: list[tuple[ProjectTask, Followup]]
    reopen: list[tuple[ProjectTask, str]]
    retitle: tuple[tuple[ProjectTask, str], ...] = ()


def _stale_rests(session: Session, closing: set[UUID]) -> tuple[tuple[ProjectTask, str], ...]:
    """Открытые задачи, в тексте которых остаток уже другой: часть запустили или задание отменили. Только задачи, чей текст
    остаток называет: заведённые раньше и написанные людьми не переписываются."""
    found: list[tuple[ProjectTask, str]] = []
    repository = SqlAlchemyProjectTaskRepository(session)
    for kind in KINDS.values():
        if kind.rest is None:
            continue
        tasks = [task for task in repository.open_of_kinds((kind.key,)) if task.id not in closing
                 and _names_rest(task.title, kind.text(task.project, task.item_index))]
        rests = kind.rest(session, tasks) if tasks else {}
        for task in tasks:
            title = kind.text(task.project, task.item_index) + rests.get(task.id, "")
            if title != task.title:
                found.append((task, title))
    return tuple(found)


def plan_pass(session: Session, only_rule: str | None = None) -> PassPlan:
    close = followed_up(session, only_rule)
    retitle = _stale_rests(session, {task.id for task, _why in close}) if only_rule is None else ()
    return PassPlan(close, reopen_candidates(session, only_rule), retitle)


def _event_counts(session: Session, event_type: str, ids: list[UUID]) -> dict[UUID, int]:
    counts: dict[UUID, int] = {}
    if ids:
        for task_id in session.scalars(select(AuditEventRow.aggregate_id).where(
            AuditEventRow.event_type == event_type, AuditEventRow.aggregate_id.in_(ids),
        )):
            counts[task_id] = counts.get(task_id, 0) + 1
    return counts


def apply_pass(session: Session, plan: PassPlan, now: datetime) -> tuple[int, int]:
    """Выполняет ровно этот план в сессии (без фиксации): (закрыто, открыто заново). Id событий — от id задачи и номера
    круга: первое закрытие — `arbiter-close` (как раньше), после k открытий правилом — `arbiter-close:k`; открытие —
    `arbiter-reopen:k`. Гонка двух проходов упрётся в первичный ключ журнала."""
    repository = SqlAlchemyProjectTaskRepository(session)
    audit = SqlAlchemyAuditRepository(session)
    rounds = _event_counts(session, REOPENED_BY_RULE_EVENT, [task.id for task, _why in plan.close]
                           + [task.id for task, _rule in plan.reopen])
    for task, why in plan.close:
        k = rounds.get(task.id, 0)
        repository.save(task.close(now, AUTO_CLOSER))
        audit.add(AuditEvent(
            id=uuid5(task.id, "arbiter-close" if k == 0 else f"arbiter-close:{k}"), aggregate_id=task.id,
            event_type=TASK_CLOSED_EVENT, actor=ARBITER, occurred_at=now,
            details={
                "kind": task.kind, "project": task.project, "item_index": task.item_index,
                "rule": why.rule, "reason": why.reason,
                **({"job": why.job, "job_id": str(why.job_id)} if why.job_id is not None else {}),
            },
        ))
    for task, rule in plan.reopen:
        if task.closed_by != AUTO_CLOSER or task.is_open:
            raise ProjectTaskError(f"Задачу {task.id} арбитр не закрывал — открыть заново нельзя")
        repository.save(replace(task, status=ProjectTaskStatus.OPEN, closed_at=None, closed_by=""))
        audit.add(AuditEvent(
            id=uuid5(task.id, f"arbiter-reopen:{rounds.get(task.id, 0)}"), aggregate_id=task.id,
            event_type=REOPENED_BY_RULE_EVENT, actor=ARBITER, occurred_at=now,
            details={
                "kind": task.kind, "project": task.project, "item_index": task.item_index, "rule": rule,
                "reason": f"Условие правила {rule} больше не выполняется: дело снова не сделано",
            },
        ))
    for task, title in plan.retitle:  # задачу, которую тем временем закрыли, не трогает
        session.execute(update(ProjectTaskRow).where(
            ProjectTaskRow.id == task.id, ProjectTaskRow.status == ProjectTaskStatus.OPEN.value,
            ProjectTaskRow.title == task.title,
        ).values(title=title))
    return len(plan.close), len(plan.reopen)


def close_followed_up(now: datetime, sessions: sessionmaker[Session]) -> int:
    """Проход арбитра (таймер воркера): закрывает задачи, дело по которым сделано, и открывает заново закрытые им по
    обратимому правилу, если условие пропало; сколько изменено. Каждое закрытие и открытие — событие журнала с правилом;
    поправленный в тексте остаток события не пишет."""
    with sessions() as session:
        plan = plan_pass(session)
        closed, reopened = apply_pass(session, plan, now)
        if closed or reopened or plan.retitle:
            session.commit()
        return closed + reopened + len(plan.retitle)


# ── Команда: что арбитр сделает (прогон на копии базы перед выпуском) ────


def _rows(plan: PassPlan) -> list[dict[str, str]]:
    rows = [
        {"action": "close", "task_id": str(task.id), "project": task.project, "item_index": task.item_index,
         "kind": task.kind, "title": task.title, "rule": why.rule, "reason": why.reason,
         "created": f"{_wall(task.created_at):%d.%m.%Y}"}
        for task, why in plan.close
    ] + [
        {"action": "reopen", "task_id": str(task.id), "project": task.project, "item_index": task.item_index,
         "kind": task.kind, "title": task.title, "rule": rule, "reason": "условие правила больше не выполняется",
         "created": f"{_wall(task.created_at):%d.%m.%Y}"}
        for task, rule in plan.reopen
    ]
    return sorted(rows, key=lambda row: (row["action"], row["kind"], row["rule"], row["project"], row["item_index"], row["task_id"]))


def report(plan: PassPlan) -> str:
    """Текст отчёта: итоги, разбивка «вид · правило · сколько», строка на задачу."""
    rows = _rows(plan)
    lines = [f"Закроет арбитр: {len(plan.close)}", f"Откроет заново: {len(plan.reopen)}"]
    counts: dict[tuple[str, str, str], int] = {}
    for row in rows:
        key = (row["action"], row["kind"], row["rule"])
        counts[key] = counts.get(key, 0) + 1
    lines += [f"  {'закрыть' if action == 'close' else 'открыть'} · {kind} · {rule}: {count}"
              for (action, kind, rule), count in sorted(counts.items())]
    if plan.retitle:
        lines.append(f"  поправить остаток в тексте: {len(plan.retitle)}")
    lines += [
        f"{'закрыть' if row['action'] == 'close' else 'открыть'} | {row['project']} | {row['item_index'] or '—'} | "
        f"{row['kind']} | {row['rule']} | {row['reason']} | {row['created']}"
        for row in rows
    ]
    return "\n".join(lines)


def preview(sessions: sessionmaker[Session], only_rule: str | None = None) -> str:
    """Отчёт о следующем проходе (только чтение)."""
    with sessions() as session:
        return report(plan_pass(session, only_rule))


def run_command(sessions: sessionmaker[Session], *, apply: bool, now: datetime, only_rule: str | None = None,
                json_path: str | None = None) -> tuple[str, int]:
    """Посчитать план один раз; при `apply` — выполнить ровно его в той же транзакции и сверить, что закрыто и открыто
    столько, сколько показано (иначе откат и код 1). `json_path` — план списком строк в файл."""
    import json

    with sessions() as session:
        plan = plan_pass(session, only_rule)
        text = report(plan)
        if json_path:
            with open(json_path, "w", encoding="utf-8", newline="") as file:
                json.dump(_rows(plan), file, ensure_ascii=False, indent=1)
        if not apply:
            session.rollback()
            return text, 0
        closed, reopened = apply_pass(session, plan, now)
        session.flush()
        statuses = dict(session.execute(select(ProjectTaskRow.id, ProjectTaskRow.status).where(
            ProjectTaskRow.id.in_([task.id for task, _why in plan.close] + [task.id for task, _rule in plan.reopen]),
        )).all())
        really_closed = sum(statuses.get(task.id) == ProjectTaskStatus.DONE.value for task, _why in plan.close)
        really_opened = sum(statuses.get(task.id) == ProjectTaskStatus.OPEN.value for task, _rule in plan.reopen)
        if (really_closed, really_opened) != (len(plan.close), len(plan.reopen)) or (closed, reopened) != (really_closed, really_opened):
            session.rollback()
            return (text + f"\nОШИБКА: показано закрыть {len(plan.close)} / открыть {len(plan.reopen)}, "
                    f"вышло {really_closed} / {really_opened} — ничего не записано"), 1
        session.commit()
        return text + f"\nЗакрыто: {closed}\nОткрыто заново: {reopened}", 0


ALL_RULES = ("card_job", "run_launched", "job_after", "kit_job", "running_without_kit", "done_without_kit", "kb_made",
             "shipment", "all_picked", "awaiting_pick")


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m app.workflows.arbiter --dry-run [--only-rule R] [--json plan.json]` — что сделает проход арбитра;
    `--apply` — выполнить ровно показанное одной транзакцией (то же, что проход воркера: событие журнала на каждую)."""
    import argparse
    import os
    import sys

    from app.shared.clock import shop_now

    parser = argparse.ArgumentParser(description="Закрыть задачи, дело по которым сделано, и открыть заново закрытые "
                                                 "по пропавшему условию. Сначала --dry-run.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="только показать, ничего не пишет")
    mode.add_argument("--apply", action="store_true", help="выполнить показанное (событие журнала на каждую задачу)")
    parser.add_argument("--only-rule", choices=ALL_RULES, help="только задачи этого правила")
    parser.add_argument("--json", dest="json_path", help="записать план списком в этот файл")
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
        text, code = run_command(
            sessionmaker(bind=engine, expire_on_commit=False, class_=Session), apply=args.apply, now=shop_now(),
            only_rule=args.only_rule, json_path=args.json_path,
        )
    finally:
        engine.dispose()
    print(text, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
