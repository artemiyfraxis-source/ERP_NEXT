"""Which КБ of a project have already been worked on: nobody rewrites them silently (28.12.2026: the partner's feed renamed
and emptied КБ whose techcards were issued and whose pieces were made and shipped).

A КБ has a history once it has an issued ЭТК or a ТД kit past its draft, a shop task that is not cancelled (or cancelled
with work, measurements or issued marks on it), a kit request that is not cancelled, an active techcard reserve or a ГРН
picked in its rows, finished goods that were accepted, packed, shipped or named in a shipment or the journal, or a stage
set by hand past «Новый» — by the stage window, by quantities typed into it, or by an old marker word («ТК готова», «КБ
набрана», «Распланировано»): a КБ made before the ERP has nothing else. A purchase is made for the project, not for a
КБ: every КБ whose composition asks for an article ordered for the project counts — changing it leaves bought material
without a use and orders the new one anew. A mark set back to «Новый» or «авто» is no history. A КБ needs no card for
it: «Обновить из расчёта» used to drop КБ from the card with their work left behind, and a deleted project leaves its
moved goods.

Read in the caller's write transaction, after it has taken the project lock (`lock_project_run`): issuing an ЭТК,
launching a task, sending a kit, holding a reserve, accepting goods and setting a stage by hand take the same lock, so
what they commit is either seen here or waits for the caller. A purchase request and a kit request typed by hand
(`POST /api/issues`) do not take it: they are seen once committed. One committed between this read and the caller's commit
leaves what «the caller first, the request after» would: it copies nothing from the card, and the next read sees it."""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus, item_index_key, kb_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyKitReserveRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository, SqlAlchemyProductionRepository
from app.modules.production.plan import KIT_STAGES, KitMark, kb_progress_stage, summarize_kit_marks
from app.modules.requests.domain import RequestStatus
from app.modules.requests.infrastructure import SqlAlchemyRequestRepository
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository
from app.modules.techcards.kitsets import Kitset
from app.modules.techcards.partner_feed import kb_index

ISSUED = "ЭТК выдана"
TASK = "есть задание цеха"
CANCELLED_TASK = "есть отменённое задание, по которому работали"
PRINTED = "есть отменённое задание с выданными метками или номерами"
KIT = "есть заявка на комплектацию"
RESERVE = "есть резерв склада"
GOODS = "есть движение готовой продукции"
LOT = "в составе выбран ГРН"
ORDERED = "материал заказан"
STAGE = "этап отмечен вручную"


def _article(value: str | None) -> str:
    return " ".join(str(value or "").split()).casefold()


def _stage_by_hand(mark: KitMark) -> bool:
    """`summarize_kit_marks` has already read the old words and dropped what «авто» cleared."""
    return (mark.stage in KIT_STAGES[1:] or mark.tc or mark.kit
            or (mark.progress is not None and kb_progress_stage(mark.progress) != KIT_STAGES[0]))


def _key(index: str | None) -> str:
    return item_index_key(kb_index(index))  # «KБ5» typed with a Latin letter is our «КБ5»


class KbHistory:
    """`item_index_key` of a КБ → why it is not rewritten, in words."""

    def __init__(self, reasons: dict[str, tuple[str, ...]], made: dict[str, Decimal] | None = None) -> None:
        self._reasons = reasons
        self._made = made or {}

    def has(self, index: str) -> bool:
        return _key(index) in self._reasons

    def reasons(self, index: str) -> tuple[str, ...]:
        return self._reasons.get(_key(index), ())

    @property
    def indexes(self) -> frozenset[str]:
        return frozenset(self._reasons)

    def made(self, index: str) -> Decimal:
        """How much of the КБ is accepted or shipped: its run never goes below."""
        return self._made.get(_key(index), Decimal("0"))

    def why(self, index: str) -> str:
        return ", ".join(self.reasons(index))


def kb_history(session: Session, project: str, kitset: Kitset | None = None) -> KbHistory:
    """`kitset` — the project's card when there is one: a row with a ГРН is somebody's choice even with no reserve left."""
    found: dict[str, list[str]] = {}

    def add(index: str | None, reason: str) -> None:
        reasons = found.setdefault(_key(index), [])
        if reason not in reasons:
            reasons.append(reason)

    for index in SqlAlchemyTechcardRepository(session).issued_items(project):
        add(index, ISSUED)
    production = SqlAlchemyProductionRepository(session)
    tasks = production.for_project(project)
    cancelled = [task.id for task in tasks if task.status is ProductionStatus.CANCELLED]
    worked = production.worked(cancelled) | production.evidenced(cancelled) if cancelled else set()
    printed = production.marks_issued(cancelled) if cancelled else set()  # with or without factory numbers on them
    for task in tasks:
        if task.status is not ProductionStatus.CANCELLED:
            add(task.item, TASK)
        elif task.id in worked:
            add(task.item, CANCELLED_TASK)
        elif task.id in printed:
            add(task.item, PRINTED)
    for assembly in kitset.assemblies if kitset is not None else ():
        if any(row.lot is not None for row in assembly.components):
            add(assembly.index, LOT)
    ordered = {
        _article(request.design_article) for request in SqlAlchemyRequestRepository(session).for_project(project)
        if request.status is not RequestStatus.CANCELLED
    } - {""}
    for assembly in kitset.assemblies if kitset is not None and ordered else ():
        if any(row.per_unit > 0 and _article(row.article) in ordered for row in assembly.components):
            add(assembly.index, ORDERED)
    for request in SqlAlchemyFulfillmentRepository(session).for_project(project):
        if request.status is not FulfillmentStatus.CANCELLED and kb_of(request.purpose):
            add(kb_of(request.purpose), KIT)
    for reserve in SqlAlchemyKitReserveRepository(session).for_project(project):
        if reserve.active:
            add(reserve.item_index, RESERVE)
    shipping = SqlAlchemyFinishedGoodsRepository(session)
    goods = shipping.for_project(project)
    ids = [good.id for good in goods]
    named = shipping.in_shipments(ids) | shipping.in_journal(ids)
    made: dict[str, Decimal] = {}
    for good in goods:
        made[_key(good.item_index)] = max(made.get(_key(good.item_index), Decimal("0")), good.accepted, good.sent)
        if good.accepted > 0 or good.shipped > 0 or good.sent > 0 or good.id in named:
            add(good.item_index, GOODS)
    for key, mark in summarize_kit_marks(SqlAlchemyPlanEventRepository(session).of_project(project)).items():
        index = key.partition("|")[2]
        if index and _stage_by_hand(mark):  # a mark without a КБ is ignored by the stage ladder as well
            add(index, STAGE)
    return KbHistory({key: tuple(reasons) for key, reasons in found.items()}, made)
