"""Этикетка ГРН акта приёмки ГП (владелец 22.10.2026): кнопка «Печать» у ГРН «ГП.YY.NNNNNNN» в «Приёмке с производства».

Акт приёмки живёт в Shipping, очередь печати этикеток — в Warehouse; связывает их этот сценарий (межмодульный код только
здесь, как у остальных `workflows/`): берёт акт и КБ из Shipping, собирает `GrnLabelData` и ставит задание в ту же
очередь, откуда его забирает агент печати склада. Задание — `kind="lot"`, `lot_id` = id акта (в очереди это просто
ссылка без внешнего ключа; партий склада у ГП нет, схема не меняется). Рисуется по шаблону этикетки вида «intake»
конструктора этикеток (владелец 23.10.2026): сохранённому для текущего формата или встроенному.

Партия запаса ГП без заказа (0232) печатается тем же путём: ГРН не нашёлся у актов — ищется у партий запаса; в строке
артикула — артикул КД партии, штук — ещё не переданные в КБ, `lot_id` задания — id партии."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.orm import Session

from app.shared.project_identity import display_grn_context
from app.modules.shipping.infrastructure import (
    FinishedGoodRow, FinishedGoodsActRow, FinishedGoodsStockLotRow, SqlAlchemyFinishedGoodsRepository,
)
from app.modules.warehouse.label_jobs import LabelJobRow
from app.modules.warehouse.labels.layout import GrnLabelData
from app.modules.warehouse.labels.template import LabelContent, intake_content
from app.modules.warehouse.labels_application import (
    SAMPLES_RECENT, PrintResult, SampleSource, label_settings, print_label, register_sample_source,
)

GOODS_WAREHOUSE = "ГП"  # склад готовой продукции — вторая часть строки «место · склад» на этикетке
NOT_FOUND = "Акт приёмки с таким ГРН не найден"


@dataclass(frozen=True)
class ActLabel:
    act_id: UUID
    data: GrnLabelData
    project: str = ""
    item_index: str = ""
    registry_fields: dict = field(default_factory=dict)

    @property
    def content(self) -> LabelContent:
        """The values of the «intake» label template (the designer's fields of «Приёмка с производства»)."""
        data = self.data
        if self.registry_fields:
            if not set(self.registry_fields) <= {item.name for item in fields(GrnLabelData)}:
                raise ValueError("Печать нового ГРН требует шаблонов категорий ГРН; обновите модуль печати")
            data = replace(data, **self.registry_fields)
        return intake_content(data, self.project, self.item_index)


def _quantity(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.001")).normalize(), "f")


def act_label_data(sessions: Callable[[], Session], grn: str) -> ActLabel:
    """Что написано на этикетке акта: ГРН, «проект КБ» в строке артикула, наименование, штуки акта (за вычетом откатов),
    дата приёмки, место · «ГП». Не акт — партия запаса без заказа (`_lot_label`). KeyError — такого ГРН нет ни там, ни там."""
    with sessions() as session:
        row = session.scalar(select(FinishedGoodsActRow).where(FinishedGoodsActRow.grn == grn.strip()))
        if row is None:
            return _lot_label(session, grn)
        repo = SqlAlchemyFinishedGoodsRepository(session)
        good = repo.get(row.finished_good_id)
        if good is None:
            raise KeyError(NOT_FOUND)
        act = next((item for item in repo.acts([good.id]).get(good.id, ()) if item.id == row.id), None)
        quantity = act.net if act is not None else Decimal(row.quantity)
        # Акт перевода ошибочного прихода (0259): в строке партии — партии поставщика его складских партий.
        from .misreceipt_to_finished import source_batches
        batch = source_batches(repo.misreceipt_sources([row.id]).get(row.id, []))
        return ActLabel(row.id, GrnLabelData(
            grn=row.grn, sku=f"{good.project} {good.item_index}", item_name=good.name or good.article,
            quantity=_quantity(quantity), unit=good.unit, manufacturer_batch=batch, received_on=row.received_at,
            place=(row.location or good.location or "").strip(), warehouse=GOODS_WAREHOUSE,
        ), good.project, good.item_index, {
            "category": row.grn_category or "", "grn_id": row.grn_id, "grn_number": row.grn,
            "quality_state": row.quality_state, "quality_basis": row.quality_basis or "",
            "context": display_grn_context(session, row.grn_context),
        } if row.grn_contract_version is not None else {})


def _lot_label(session: Session, grn: str) -> ActLabel:
    """Этикетка партии запаса: ГРН, артикул КД в строке артикула, наименование, свободные штуки (не переданные в КБ),
    дата прихода, место · «ГП»; реестр ГРН (категория, качество, контекст) — как у новых актов."""
    row = session.scalar(select(FinishedGoodsStockLotRow).where(FinishedGoodsStockLotRow.grn == grn.strip()))
    if row is None:
        raise KeyError(NOT_FOUND)
    free = Decimal(row.quantity) - Decimal(row.assigned)
    return ActLabel(row.id, GrnLabelData(
        grn=row.grn, sku=row.article, item_name=row.name, quantity=_quantity(free), unit=row.unit,
        manufacturer_batch="", received_on=row.received_at, place=(row.location or "").strip(), warehouse=GOODS_WAREHOUSE,
    ), row.article, "", {
        "category": row.grn_category, "grn_id": row.grn_id, "grn_number": row.grn,
        "quality_state": row.quality_state, "quality_basis": row.quality_basis or "",
        "context": display_grn_context(session, row.grn_context),
    })


def print_act_label(sessions: Callable[[], Session], warehouse_uow_factory: Callable[[], object], grn: str, copies: int,
                    now: datetime, *, created_by: str) -> PrintResult:
    label = act_label_data(sessions, grn)
    return print_label(
        warehouse_uow_factory(), label.content, label_settings(warehouse_uow_factory()), copies, now,
        kind="lot", lot_id=label.act_id, created_by=created_by,
    )


# «Пример» of the label designer (04.12.2026 render): real acts of the category — printed lately, the longest name.

def _act_samples(uow_factory: Callable[[], object], category: str) -> list[dict]:
    in_category = FinishedGoodsActRow.grn_category == category if category else FinishedGoodsActRow.grn_category.is_(None)
    columns = (FinishedGoodsActRow.id, FinishedGoodsActRow.grn, FinishedGoodRow.project, FinishedGoodRow.item_index,
               FinishedGoodRow.name)
    with uow_factory() as uow:
        session = uow.session
        joined = (select(*columns, func.max(LabelJobRow.created_at))
                  .join(FinishedGoodRow, FinishedGoodRow.id == FinishedGoodsActRow.finished_good_id)
                  .join(LabelJobRow, LabelJobRow.lot_id == FinishedGoodsActRow.id)
                  .where(LabelJobRow.kind == "lot", in_category).group_by(*columns)
                  .order_by(func.max(LabelJobRow.created_at).desc()).limit(SAMPLES_RECENT))
        longest = session.execute(select(*columns, literal(None))
                                  .join(FinishedGoodRow, FinishedGoodRow.id == FinishedGoodsActRow.finished_good_id)
                                  .where(in_category).order_by(func.length(FinishedGoodRow.name).desc(),
                                                               FinishedGoodsActRow.grn).limit(1)).all()

        def row(found, group: str, note: str = "") -> dict:
            _id, grn, project, item_index, name, at = found
            return {"id": grn, "number": grn, "group": group, "note": note, "at": at.isoformat() if at else None,
                    "text": " · ".join(part for part in (f"{project} {item_index}".strip(), name) if part)}
        return ([row(found, "recent") for found in session.execute(joined).all()]
                + [row(found, "check", f"самое длинное наименование ({len(found[4])} зн.)") for found in longest])


def _act_sample(uow_factory: Callable[[], object], grn: str) -> LabelContent:
    with uow_factory() as uow:
        return act_label_data(lambda: nullcontext(uow.session), grn).content


# The acts are «Приёмка с производства» data: shipping's rights to see them; a test print also needs them.
register_sample_source("intake", SampleSource(listing=_act_samples, content=_act_sample,
                                             read=(("shipping", "shipping_goods"), "view"),
                                             test_print=(("shipping", "shipping_goods"), "view")))
