"""Which КБ of a project have already been worked on: nobody rewrites them silently (28.12.2026: the partner's feed renamed
and emptied КБ whose techcards were issued and whose pieces were made and shipped).

A КБ has a history once it has an issued ЭТК or a ТД kit past its draft, a shop task or a kit request that is not cancelled,
an active techcard reserve, finished goods that were accepted, packed, shipped or named in a shipment or the journal, or a
stage set by hand past «Новый» — by the stage window, by quantities typed into it, or by an old marker word («ТК готова», «КБ
набрана», «Распланировано»): a КБ made before the ERP has nothing else. A mark set back to «Новый» or «авто» is no history.

Read in the caller's write transaction, after it has taken the project lock (`lock_project_run`): issuing an ЭТК, launching a
task, sending a kit, holding a reserve, accepting goods and setting a stage by hand take the same lock, so what they commit is
either seen here or waits for the caller. A kit request typed by hand does not take it: it is seen once committed."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus, item_index_key, kb_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyKitReserveRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository, SqlAlchemyProductionRepository
from app.modules.production.plan import KIT_STAGES, KitMark, kb_progress_stage, summarize_kit_marks
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository

ISSUED = "ЭТК выдана"
TASK = "есть задание цеха"
KIT = "есть заявка на комплектацию"
RESERVE = "есть резерв склада"
GOODS = "есть движение готовой продукции"
STAGE = "этап отмечен вручную"


def _stage_by_hand(mark: KitMark) -> bool:
    """`summarize_kit_marks` has already read the old words and dropped what «авто» cleared."""
    return (mark.stage in KIT_STAGES[1:] or mark.tc or mark.kit
            or (mark.progress is not None and kb_progress_stage(mark.progress) != KIT_STAGES[0]))


class KbHistory:
    """`item_index_key` of a КБ → why it is not rewritten, in words."""

    def __init__(self, reasons: dict[str, tuple[str, ...]]) -> None:
        self._reasons = reasons

    def has(self, index: str) -> bool:
        return item_index_key(index) in self._reasons

    def why(self, index: str) -> str:
        return ", ".join(self._reasons.get(item_index_key(index), ()))


def kb_history(session: Session, project: str) -> KbHistory:
    found: dict[str, list[str]] = {}

    def add(index: str | None, reason: str) -> None:
        reasons = found.setdefault(item_index_key(index), [])
        if reason not in reasons:
            reasons.append(reason)

    for index in SqlAlchemyTechcardRepository(session).issued_items(project):
        add(index, ISSUED)
    for task in SqlAlchemyProductionRepository(session).for_project(project):
        if task.status is not ProductionStatus.CANCELLED:
            add(task.item, TASK)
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
    for good in goods:
        if good.accepted > 0 or good.shipped > 0 or good.sent > 0 or good.id in named:
            add(good.item_index, GOODS)
    for key, mark in summarize_kit_marks(SqlAlchemyPlanEventRepository(session).of_project(project)).items():
        index = key.partition("|")[2]
        if index and _stage_by_hand(mark):  # a mark without a КБ is ignored by the stage ladder as well
            add(index, STAGE)
    return KbHistory({key: tuple(reasons) for key, reasons in found.items()})
