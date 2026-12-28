"""Which КБ of a project have already been worked on: nobody rewrites them silently (28.12.2026: the partner's feed renamed
and emptied КБ whose techcards were issued and whose pieces were made and shipped).

A КБ has a history once it has an issued ЭТК or a ТД kit past its draft, a shop task or a kit request that is not cancelled,
an active techcard reserve, or finished goods that were accepted, packed, shipped or named in a shipment or the journal.

Read in the caller's write transaction, after it has taken the project lock (`lock_project_run`): issuing an ЭТК, launching a
task, sending a kit, holding a reserve and accepting goods take the same lock, so what they commit is either seen here or
waits for the caller. Two writers do not take it: a kit request typed by hand and a mark of a stage set by hand — the first
is seen once committed, the second is not a history here."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.modules.fulfillment.domain import FulfillmentStatus, item_index_key, kb_of
from app.modules.fulfillment.infrastructure import SqlAlchemyFulfillmentRepository, SqlAlchemyKitReserveRepository
from app.modules.production.domain import ProductionStatus
from app.modules.production.infrastructure import SqlAlchemyProductionRepository
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.infrastructure import SqlAlchemyTechcardRepository

ISSUED = "ЭТК выдана"
TASK = "есть задание цеха"
KIT = "есть заявка на комплектацию"
RESERVE = "есть резерв склада"
GOODS = "есть движение готовой продукции"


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
    return KbHistory({key: tuple(reasons) for key, reasons in found.items()})
