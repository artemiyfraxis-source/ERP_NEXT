"""Что цех уже взял из выданных позиций комплекта (владелец 08.12.2026, «Вернуть на склад»): вернуть на склад нельзя
то, что производство отчитало (consumed) или держит в идущей / приостановленной сессии (held) — `MaterialSource.available`
вычитает те же две величины. Комплектация не импортирует производство: этот workflow отдаёт ей читателя, который
работает в ЕЁ транзакции (после блокировки строк выдачи — тех же, что блокирует производство), а не в отдельной."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.modules.production.infrastructure import SqlAlchemyMaterialRepository


class ProductionLineUse:
    """`fulfillment.application.LineUseReader` over production's tables, on the fulfillment unit of work's session."""

    def __init__(self, session: Session):
        self.materials = SqlAlchemyMaterialRepository(session)

    def used(self, line_ids: Sequence[UUID]) -> dict[UUID, Decimal]:
        return self.materials.used(line_ids)


def production_line_use(session: Session) -> ProductionLineUse:
    """`line_use_factory` of `SqlAlchemyFulfillmentUnitOfWork` (wired in `app.database.build_fulfillment_uow_factory`)."""
    return ProductionLineUse(session)
