"""Сданные цехом штуки КБ для выдачи частями (владелец 07.12.2026): «сдано больше, чем выдано» читается из
производства тем же способом, что и приёмка ГП (`finished_goods.read_delivered` → `KbProduction.delivered`), по ключу
`kit_stage_key(проект, КБ)`. Модули друг друга не импортируют — их склеивает этот workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from uuid import UUID

from app.modules.fulfillment.application import kit_key
from app.modules.fulfillment.domain import FulfillmentKind, FulfillmentRequest, over_report_pieces
from app.modules.production.plan import kit_stage_key

from .finished_goods import read_delivered


def _kit_stage_key(request: FulfillmentRequest) -> str | None:
    """Ключ КБ заявки: тот же проект и индекс, по которым заявка связана с КБ (`kit_key`), в форме ГП."""
    if request.kind is not FulfillmentKind.MAIN or request.kb_quantity is None:
        return None
    key = kit_key(request.purpose)
    return kit_stage_key(*key) if key else None


def delivered_pieces_for(
    requests: Iterable[FulfillmentRequest], production_factory: Callable[[], object] | None,
) -> dict[UUID, int | None]:
    """Заявка → сдано шт цехом (целых), одним чтением на проект; None — КБ без количества, без проекта или без
    сданных изделий (нет заданий). Без фабрики производства — всё None (поля на экране пустые)."""
    wanted = {request.id: _kit_stage_key(request) for request in requests}
    result: dict[UUID, int | None] = {request_id: None for request_id in wanted}
    keys = {key for key in wanted.values() if key}
    if not keys or not callable(production_factory):
        return result
    projects = sorted({key.split("|", 1)[0] for key in keys})
    delivered: dict[str, int] = {}
    with production_factory() as uow:
        for project in projects:
            for key, kb in read_delivered(uow, uow.production.for_project(project)).items():
                if key in keys:
                    delivered[key] = int(kb.delivered)
    for request_id, key in wanted.items():
        if key is not None and key in delivered:
            result[request_id] = delivered[key]
    return result


def delivered_pieces_reader(production_factory: Callable[[], object] | None) -> Callable[[FulfillmentRequest], int | None]:
    """`app.state.kit_delivered_reader`: заявка → сдано шт или None (подтверждение «сдано больше» возвращает 422)."""
    def read(request: FulfillmentRequest) -> int | None:
        return delivered_pieces_for([request], production_factory).get(request.id)
    return read


def over_reported(delivered: int | None, pieces_issued: int, pieces_waived: int) -> int | None:
    """«Сдано больше, чем выдано» still to confirm (issued and already confirmed pieces subtracted); None — not read."""
    return None if delivered is None else over_report_pieces(delivered, pieces_issued, pieces_waived)
