"""«Приёмка с производства» (владелец 14.10.2026): «там будет список всего, что у нас в работе, и Алексей должен мочь
это принимать» — частичная приёмка в порядке вещей.

Только чтение. Строка — КБ открытого проекта (реестр проектов плана: не «Отменён», не «Закрыт»), в том числе ещё не
запущенная, пока заказанное не уехало целиком (`sent >= needed` — строки нет). По КБ: этап лестницы (`KIT_STAGES`, как в
производственном плане), сколько нужно, запущено в заданиях, сдано цехом, принято складом, упаковано, уехало и сколько
можно принять сейчас (`remaining`: сдано − принято; без заданий на этапе «В работе» и дальше — заказано − принято). Приёмка — `finished_goods.accept_batch` / `accept_one`.

Читается одной сессией и пачками: реестр, журнал плана, наборы и карточки ТК открытых проектов, живые задания этих
проектов, их коробки, ОТК, сдачи и выход, ГП — без сборки всего производственного плана (снабжение, календарь)."""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus
from app.modules.fulfillment.infrastructure import FulfillmentRequestRow
from app.modules.production.domain import ProductionStatus, ProductionTask
from app.modules.production.infrastructure import (
    ProductionBoxRow,
    ProductionTaskRow,
    SqlAlchemyDeliveryRepository,
    SqlAlchemyOutputRepository,
    SqlAlchemyPlanEventRepository,
    SqlAlchemyPlanProjectRepository,
    SqlAlchemyProductionRepository,
    SqlAlchemyQcRepository,
)
from app.modules.production.plan import (
    PlanEvent,
    PlanProjectSnapshot,
    ProjectJournal,
    kit_stage_key,
    normalize_project_number,
    project_stage,
    project_terminal,
    summarize_journal,
    summarize_kit_marks,
)
from app.modules.production.qc_pieces import BoxJournal
from app.modules.production.traceability import BoxStatus
from app.modules.shipping.domain import AcceptanceAct, FinishedGood, PackPermission, whole_order_accepted
from app.modules.shipping.infrastructure import PackPermissionRow, SqlAlchemyPackPermissionRepository, SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitset_infrastructure import SqlAlchemyKitsetRepository
from app.modules.techcards.kitsets import Kitset
from app.modules.techcards.project_cards import TechcardStatus

from .finished_goods import KbProduction, TaskShare, read_delivered
from .goods_qc import OtkFacts, read_otk_facts
from .production_plan import excluded_indexes, issued_runs, kit_stage_facts, project_kits
from .project_registry import CLOSED_PROJECT_STATUS
from .production_intake_packing import order_quantities

ZERO = Decimal("0")
LIVE_TASKS = (ProductionStatus.RUNNING.value, ProductionStatus.DONE.value)
# Заявки на комплект, которые лестница читает как «КБ набрана» (тот же набор, что в `kit_stage_facts`).
PICKED_KITS = (
    FulfillmentStatus.COMPLETE, FulfillmentStatus.READY, FulfillmentStatus.PARTLY_ISSUED, FulfillmentStatus.ISSUED,
    FulfillmentStatus.RETURNED, FulfillmentStatus.DONE,
)


# ── Строка списка ───────────────────────────────────────────────────────────────────────────────────────────────


# Этапы «в работе»: КБ принимается до заказанного — с заданиями цеха или без (владелец 28.10.2026: «всё, что в работе,
# можно принять» — цех пока не ведёт всё через задания ERP); «Готово», «ОТК», «ОТК пройден» — сделано, ждёт приёмки
# (29.10).
ACCEPT_WITHOUT_TASKS_STAGES = frozenset({"В работе", "Готово", "ОТК", "ОТК пройден"})


@dataclass(frozen=True)
class IntakeRow:
    project: str
    customer: str
    deadline: date | None
    item_index: str
    name: str
    unit: str
    stage: str
    needed: Decimal
    launched: Decimal
    delivered: Decimal
    accepted: Decimal
    packed: Decimal
    sent: Decimal
    good: FinishedGood | None = None
    tasks: tuple[TaskShare, ...] = ()
    acts: tuple[AcceptanceAct, ...] = ()
    project_stage: str = ""  # низший этап по всем КБ проекта, отгруженные включены
    # Упаковывать можно: лимит упаковки КБ (0169) ещё не выбран (`pack_permission_remaining` > 0).
    pack_allowed: bool = False
    pack_permission_quantity: Decimal = ZERO
    pack_permission_remaining: Decimal = ZERO
    pack_permission_version: int = 0
    pack_auto_allowed: bool = False
    # Принято излишком — партиями запаса сверх заказа КБ (0232): из сданного цехом, но не в КБ; второй раз не предлагается.
    surplus: Decimal = ZERO
    # Что ОТК сказал про изделия КБ (`goods_qc`); None — изделий в ERP нет, ОТК ведут вне ERP.
    otk: OtkFacts | None = None
    # Акт перевода ошибочного прихода в ГП (0259) → партии склада, из которых он принят; отменённых переводов нет.
    act_sources: Mapping[UUID, list[dict]] = field(default_factory=dict)

    @property
    def taken_from_shop(self) -> Decimal:
        """Принято складом от цеха: в КБ и излишком; переданное в КБ из запаса без заказа (0233) — не от цеха."""
        return self.accepted - (self.good.transferred if self.good is not None else ZERO) + self.surplus

    @property
    def _from_lots(self) -> Decimal:
        """Штуки актов перевода ошибочного прихода: пришли партиями склада, а не из заданий ERP."""
        return sum((act.net for act in self.acts if act.id in self.act_sources), ZERO)

    @property
    def _taken_for_otk(self) -> Decimal:
        """Принятое, которое сравнивают с изделиями ERP: без отгруженного до ERP и без переведённого из партий склада —
        эти штуки не из её заданий."""
        before_erp = self.good.before_erp if self.good is not None else ZERO
        return max(self.taken_from_shop - before_erp - self._from_lots, ZERO)

    @property
    def otk_excess(self) -> Decimal:
        """На сколько принятое складом больше годных изделий КБ (`OtkFacts.excess`) — только предупреждение."""
        return self.otk.excess(self._taken_for_otk, max(self.launched, self.delivered)) if self.otk else ZERO

    @property
    def otk_outside(self) -> Decimal:
        """Сколько принятых штук сделано вне заданий ERP: сверх изделий (`OtkFacts.outside`) и из партий склада."""
        if self.otk is None:
            return ZERO
        return self.otk.outside(self._taken_for_otk, max(self.launched, self.delivered)) + self._from_lots

    @property
    def remaining(self) -> Decimal:
        """Можно принять сейчас — тот же предел, что у `finished_goods.accept_batch` (`_limit`): КБ в работе (есть задания
        цеха или этап «в работе») — заказанное (или сданное цехом, если сдано больше) минус принятое (владелец 28.10.2026:
        «всё, что в работе, можно принять»); не запущена — сданное цехом минус принятое. Принятое — от цеха: переданное
        в КБ из запаса без заказа (0233) в предел не входит, как у `accept_into_stock`."""
        taken = self.taken_from_shop
        if self.tasks or self.stage in ACCEPT_WITHOUT_TASKS_STAGES:
            return max(max(self.needed, self.delivered) - taken, ZERO)
        return max(self.delivered - taken, ZERO)

    @property
    def location(self) -> str:
        """Место хранения ГП (появится в регистре ГП); пока поля нет — пусто."""
        return str(getattr(self.good, "location", "") or "") if self.good is not None else ""


# Факты лестницы, прочитанные колонками (без документа ТК и строк заявок): `kit_stage_facts` читает только эти поля.
@dataclass(frozen=True)
class CardFact:
    project: str
    item_index: str
    status: TechcardStatus
    updated_at: datetime
    deadline: date | None = None


@dataclass(frozen=True)
class KitRequestFact:
    purpose: str
    status: FulfillmentStatus
    # Когда закрыли остаток («Закрыть остаток»): такой комплект ушёл меньше КБ и «набранным» не считается.
    remainder_closed: datetime | None = None


@dataclass(frozen=True)
class BoxFact:
    id: UUID
    task_id: UUID
    operation_id: UUID
    status: BoxStatus
    quantity: Decimal | None = None


@dataclass(frozen=True)
class IntakeFacts:
    projects: tuple[PlanProjectSnapshot, ...] = ()
    events: tuple[PlanEvent, ...] = ()
    kitsets: tuple[Kitset, ...] = ()
    cards: tuple[CardFact, ...] = ()
    tasks: tuple[ProductionTask, ...] = ()
    production: Mapping[str, KbProduction] = field(default_factory=dict)
    goods: tuple[FinishedGood, ...] = ()
    acts: Mapping[UUID, tuple[AcceptanceAct, ...]] = field(default_factory=dict)
    kit_requests: tuple[KitRequestFact, ...] = ()
    boxes: tuple[BoxFact, ...] = ()
    inspected: Collection[UUID] = frozenset()
    # Брак коробки ОТК (`qc_pieces.BoxJournal`): коробки R / C и должное по браку — для штук лестницы.
    box_journal: BoxJournal = BoxJournal()
    worked: Collection[UUID] = frozenset()
    pack_permissions: Mapping[tuple[str, str], PackPermission] = field(default_factory=dict)
    # id строки ГП → штук, принятых излишком (`finished_goods_stock_lots`, origin 'surplus').
    surplus: Mapping[UUID, Decimal] = field(default_factory=dict)
    # `kit_stage_key` КБ → решения ОТК по её изделиям (`goods_qc.read_otk_facts`).
    otk: Mapping[str, OtkFacts] = field(default_factory=dict)
    # id акта → партии склада перевода ошибочного прихода (`misreceipt_sources`).
    act_sources: Mapping[UUID, list[dict]] = field(default_factory=dict)


def is_closed(snapshot: PlanProjectSnapshot, journal: ProjectJournal | None) -> bool:
    """Отменён (запись журнала «Статус проекта» сильнее реестра) или «Закрыт» в реестре — как у списка проектов заявок."""
    if journal is not None and journal.status is not None:
        return bool(journal.status)
    return (
        snapshot.terminal or bool(project_terminal(snapshot, None))
        or str(snapshot.status or "").strip() == CLOSED_PROJECT_STATUS
    )


def open_projects(projects: Iterable[PlanProjectSnapshot], events: Iterable[PlanEvent]) -> dict[str, PlanProjectSnapshot]:
    """№ проекта (канон) → строка реестра открытых проектов."""
    journal = summarize_journal(events)
    result: dict[str, PlanProjectSnapshot] = {}
    for item in projects:
        canon = normalize_project_number(item.project)
        if canon and canon not in result and not is_closed(item, journal.get(canon)):
            result[canon] = item
    return result


def natural_key(text: str) -> tuple:
    """КБ2 раньше КБ10: числа сравниваются числами."""
    return tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text) if part)


def intake_rows(facts: IntakeFacts) -> list[IntakeRow]:
    """КБ открытых проектов, у которых ещё не всё заказанное уехало: по сроку проекта (без срока — в конце), проекту,
    КБ по номеру."""
    consumed_by_key = {}
    for good in facts.goods:
        key = (normalize_project_number(good.project), good.item_index)
        consumed_by_key[key] = consumed_by_key.get(key, ZERO) + good.shipped
    events = tuple(facts.events)
    projects = open_projects(facts.projects, events)
    journal = summarize_journal(events)
    stage_facts, marks = kit_stage_facts(
        cards=facts.cards, tasks=facts.tasks, fulfillment=facts.kit_requests, goods=facts.goods,
        marks=summarize_kit_marks(events), boxes=facts.boxes, inspected=facts.inspected, worked=facts.worked,
        box_journal=facts.box_journal,
        runs=issued_runs(facts.cards, facts.kitsets),
    )
    kitsets = {normalize_project_number(kitset.project): kitset for kitset in facts.kitsets}
    cards_by_project: dict[str, list[CardFact]] = {}
    for card in facts.cards:
        cards_by_project.setdefault(normalize_project_number(card.project), []).append(card)
    goods_by_project: dict[str, list[FinishedGood]] = {}
    for good in facts.goods:
        goods_by_project.setdefault(normalize_project_number(good.project), []).append(good)
    production_by_project: dict[str, list[KbProduction]] = {}
    for kb in facts.production.values():
        production_by_project.setdefault(normalize_project_number(kb.project), []).append(kb)

    rows: list[IntakeRow] = []
    for canon, snapshot in projects.items():
        kitset = kitsets.get(canon)
        cards = cards_by_project.get(canon, [])
        goods = {kit_stage_key(good.project, good.item_index): good for good in goods_by_project.get(canon, [])}
        launched = production_by_project.get(canon, [])
        assemblies = {assembly.index.strip().upper(): assembly for assembly in (kitset.live_assemblies if kitset else ())}
        excluded = excluded_indexes(kitset)
        indexes = [index for index in dict.fromkeys([
            *project_kits(snapshot.project, assemblies, cards, excluded),
            *(good.item_index.strip().upper() for good in goods.values()),
            *(kb.item_index for kb in launched),
        ]) if index not in excluded]
        if not indexes:
            continue
        project_goods = goods_by_project.get(canon, [])
        planned = order_quantities(project_goods, kitset.live_assemblies if kitset else (), indexes)
        auto_allowed = whole_order_accepted(project_goods, planned)
        stage = project_stage(snapshot.project, indexes, stage_facts, "", marks)
        stages = {kit.item_index: kit.status for kit in stage.kits}
        project_journal = journal.get(canon)
        card_deadlines = [card.deadline for card in cards if card.deadline]
        deadline = (
            (project_journal.deadline if project_journal else None) or snapshot.deadline
            or (min(card_deadlines) if card_deadlines else None)
        )
        customer = snapshot.customer or (kitset.customer if kitset else "") or next(
            (good.customer for good in goods.values() if good.customer), "",
        )
        for item_index in indexes:
            key = kit_stage_key(snapshot.project, item_index)
            good, kb, assembly = goods.get(key), facts.production.get(key), assemblies.get(item_index)
            needed = good.ordered if good else (assembly.run if assembly and assembly.run > 0 else (kb.run if kb else ZERO))
            sent = good.sent if good else ZERO
            permission = facts.pack_permissions.get((canon, item_index))
            consumed = consumed_by_key.get((canon, item_index), ZERO)
            accepted = sum((item.accepted for item in project_goods if item.item_index == item_index), ZERO)
            effective = (permission or PackPermission(canon, item_index)).effective_quantity(accepted, consumed, auto_allowed)
            pack_remaining = max(effective - consumed, ZERO)
            # Всё заказанное уехало — КБ ушла из приёмки; КБ без известного тиража остаётся (решено агентом 14.10).
            if needed > 0 and sent >= needed:
                continue
            # Этап «Отгружено» (в т. ч. отгружено ещё в Google или отмечено вручную) — принимать нечего (владелец 14.10).
            if stages.get(item_index, "") == "Отгружено":
                continue
            rows.append(IntakeRow(
                project=snapshot.project, customer=customer, deadline=deadline, item_index=item_index,
                name=(good.name if good else "") or (assembly.name if assembly else "") or (kb.name if kb else "") or item_index,
                unit=good.unit if good else "шт", stage=stages.get(item_index, ""),
                needed=needed, launched=kb.run if kb else ZERO, delivered=kb.delivered if kb else ZERO,
                accepted=good.accepted if good else ZERO, packed=good.shipped if good else ZERO, sent=sent,
                good=good, tasks=kb.tasks if kb else (), project_stage=stage.status,
                pack_allowed=pack_remaining > 0,
                pack_permission_quantity=effective,
                pack_permission_remaining=pack_remaining,
                pack_permission_version=permission.version if permission else 0,
                pack_auto_allowed=auto_allowed,
                acts=tuple(act for act in facts.acts.get(good.id, ()) if act.net > 0) if good else (),
                surplus=facts.surplus.get(good.id, ZERO) if good else ZERO,
                otk=facts.otk.get(key), act_sources=facts.act_sources,
            ))
    return sorted(rows, key=lambda row: (
        row.deadline is None, row.deadline or date.max, normalize_project_number(row.project), natural_key(row.item_index),
    ))


# ── Чтение одной сессией ────────────────────────────────────────────────────────────────────────────────────────


class SqlAlchemyIntakeUnitOfWork:
    """Реестр и журнал плана, задания, сдачи, выход и ОТК (Production), наборы и ТК (Techcards), заявки на комплект
    (Fulfillment) и ГП (Shipping) — в одной сессии, только чтение."""

    def __init__(self, session_factory: Callable[[], Session]):
        self.session_factory = session_factory
        self.session: Session | None = None

    def __enter__(self) -> SqlAlchemyIntakeUnitOfWork:
        self.session = self.session_factory()
        self.production = SqlAlchemyProductionRepository(self.session)
        self.deliveries = SqlAlchemyDeliveryRepository(self.session)
        self.outputs = SqlAlchemyOutputRepository(self.session)
        self.qc = SqlAlchemyQcRepository(self.session)
        self.plan_projects = SqlAlchemyPlanProjectRepository(self.session)
        self.plan_events = SqlAlchemyPlanEventRepository(self.session)
        self.kitsets = SqlAlchemyKitsetRepository(self.session)
        self.goods = SqlAlchemyFinishedGoodsRepository(self.session)
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.session is None:
            return
        self.session.rollback()
        self.session.close()

    def _session(self) -> Session:
        if self.session is None:
            raise RuntimeError("Unit of Work has not been entered")
        return self.session

    def live_tasks(self, projects: Collection[str]) -> list[ProductionTask]:
        """Живые задания («Запущено», «Выполнено») открытых проектов: отбор одним запросом по ключу проекта."""
        rows = self._session().execute(
            select(ProductionTaskRow.id, ProductionTaskRow.project)
            .where(ProductionTaskRow.status.in_(LIVE_TASKS))
            .order_by(ProductionTaskRow.created_at, ProductionTaskRow.id)
        )
        ids = [task_id for task_id, project in rows if normalize_project_number(project) in projects]
        return [task for task in (self.production.get(task_id) for task_id in ids) if task is not None]

    def cards(self, projects: Collection[str]) -> list[CardFact]:
        row = ProjectTechcardRow
        found = self._session().execute(select(row.project, row.item_index, row.status, row.updated_at, row.deadline))
        return [
            CardFact(project, item_index, TechcardStatus(status), updated_at, deadline)
            for project, item_index, status, updated_at, deadline in found
            if normalize_project_number(project) in projects
        ]

    def kit_requests(self) -> list[KitRequestFact]:
        row = FulfillmentRequestRow
        found = self._session().execute(
            select(row.purpose, row.status, row.remainder_closed_at)
            .where(row.status.in_([status.value for status in PICKED_KITS]))
        )
        return [KitRequestFact(purpose or "", FulfillmentStatus(status), closed) for purpose, status, closed in found]

    def pack_permissions(self) -> dict[tuple[str, str], PackPermission]:
        return {(row.project_key, row.item_index): SqlAlchemyPackPermissionRepository._domain(row)
                for row in self._session().scalars(select(PackPermissionRow))}

    def otk_facts(self, projects: Collection[str]) -> dict[str, OtkFacts]:
        return read_otk_facts(self._session(), projects)

    def boxes(self, task_ids: Collection[UUID]) -> list[BoxFact]:
        if not task_ids:
            return []
        row = ProductionBoxRow
        found = self._session().execute(
            select(row.id, row.task_id, row.operation_id, row.status, row.quantity).where(row.task_id.in_(list(task_ids)))
        )
        return [
            BoxFact(box_id, task_id, operation_id, BoxStatus(status), quantity)
            for box_id, task_id, operation_id, status, quantity in found
        ]


def intake_uow_factory(shipping_uow_factory) -> Callable[[], SqlAlchemyIntakeUnitOfWork] | None:
    """Сессия над той же базой, что у модуля Shipping; None — Shipping не на SQLAlchemy."""
    if shipping_uow_factory is None:
        return None
    sessions = getattr(shipping_uow_factory(), "session_factory", None)
    if not callable(sessions):
        return None
    return lambda: SqlAlchemyIntakeUnitOfWork(sessions)


def read_intake(uow) -> IntakeFacts:
    projects = tuple(uow.plan_projects.list())
    events = tuple(uow.plan_events.list())
    active = set(open_projects(projects, events))
    if not active:
        return IntakeFacts(projects=projects, events=events)
    tasks = tuple(uow.live_tasks(active))
    task_ids = [task.id for task in tasks]
    goods = tuple(good for good in uow.goods.list(limit=1_000_000) if normalize_project_number(good.project) in active)
    acts = uow.goods.acts([good.id for good in goods])
    return IntakeFacts(
        projects=projects, events=events,
        kitsets=tuple(uow.kitsets.for_projects(
            [item.project for item in projects if normalize_project_number(item.project) in active],
        ).values()),
        cards=tuple(uow.cards(active)),
        tasks=tasks,
        production=read_delivered(uow, tasks),
        goods=goods, acts=acts,
        act_sources=uow.goods.misreceipt_sources([act.id for items in acts.values() for act in items if act.net > 0]),
        kit_requests=tuple(uow.kit_requests()),
        boxes=tuple(uow.boxes(task_ids)),
        inspected=frozenset(uow.qc.inspected_box_ids()),
        box_journal=uow.qc.box_journal(),
        worked=frozenset(uow.production.worked(task_ids)),
        pack_permissions=uow.pack_permissions(),
        surplus=uow.goods.surplus_totals([good.id for good in goods]),
        otk=uow.otk_facts(active),
    )


def production_intake(uow_factory) -> list[IntakeRow]:
    with uow_factory() as uow:
        facts = read_intake(uow)
    return intake_rows(facts)
