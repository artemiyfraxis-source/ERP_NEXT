"""Port: where a record of «База данных» is used — read before the record is deleted (owner 21.12.2026: ошибочную запись
можно удалить, только если её нигде не используют).

References keeps its records; who reads them belongs to the other modules, and they read by text (article, mark, name),
not by id. So «используется» is a match of the record's identifying texts against every reader, read-only, in the
session of the delete:

* склад: партии (артикул, наименование, артикул производителя), журнал «склад → база данных» (по id записи), правила
  поставщиков;
* приёмка: строки приёмки;
* комплектация и выдача: строки выдачи, резервы КБ;
* заявки и снабжение: заявки, строки снабжения;
* закупки: номенклатура, строки запросов цен, строки УПД;
* ЭТК: выданные и черновики техкарт проектов (документ, исходные данные, правки);
* другие таблицы базы данных: ячейки записей, которые называют артикул или марку (разъём «под кабель», строка
  Ø кабеля, оборудование).

Not read: history revisions of a techcard (they keep what was issued), finished-goods lots (they carry the product's own
article, never a reference record's), the free text of operation-card templates."""

from __future__ import annotations

import json
from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.modules.fulfillment.infrastructure import FulfillmentLineRow, FulfillmentKitReserveRow
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.purchasing.infrastructure import ItemRow, RfqLineRow, UpdLineRow
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.references.infrastructure import (
    EQUIPMENT_ROWS, MATERIAL_ROWS, RECORD_ROWS, ReferenceStockLinkRow, TechOperationRecordRow,
)
from app.modules.requests.infrastructure import RequestRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.warehouse.infrastructure import StockLotRow, SupplierItemRuleRow

MIN_KEY = 3  # an article or a mark shorter than this is not matched against free texts
MIN_SUBSTRING = 5  # in the documents of a techcard a key shorter than this must be the whole text of a value
MAX_SHOWN = 3  # examples named in a place


def _fold(value: object) -> str:
    return "".join(str(value or "").casefold().split())


def _variants(keys: Iterable[str]) -> list[str]:
    """The key as people type it: SQLite lowers only ASCII, so the usual spellings are listed beside the lowered column."""
    found: dict[str, None] = {}
    for key in keys:
        clean = " ".join(str(key or "").split())
        for item in (clean, clean.lower(), clean.upper(), clean.casefold(), clean.capitalize()):
            if item:
                found[item] = None
    return list(found)


def _matches(column, keys: list[str]):
    from sqlalchemy import func
    folded = [" ".join(key.split()).lower() for key in keys]
    return or_(column.in_(_variants(keys)), func.lower(func.trim(column)).in_(folded))


def _count_place(session: Session, place: str, columns, model, keys: list[str], label=None) -> str | None:
    """«place: N (примеры)» when any column of `model` equals a key; None otherwise."""
    if not keys:
        return None
    condition = or_(*(_matches(column, keys) for column in columns))
    rows = session.execute(select(*([label] if label is not None else [columns[0]])).select_from(model).where(condition)
                           .limit(MAX_SHOWN + 1)).all()
    if not rows:
        return None
    shown = ", ".join(str(row[0]) for row in rows[:MAX_SHOWN] if row[0])
    return f"{place}" + (f" ({shown}{'…' if len(rows) > MAX_SHOWN else ''})" if shown else "")


def _documents_place(session: Session, keys: list[str]) -> list[str]:
    """Issued ETKs and drafts of the projects: a key found as a whole value (any key) or inside a text (a long key)."""
    needles = [(_fold(key), json.dumps(" ".join(key.split()).casefold(), ensure_ascii=False)) for key in keys]
    found: dict[str, list[str]] = {}
    for row in session.execute(select(ProjectTechcardRow.project, ProjectTechcardRow.item_index, ProjectTechcardRow.status,
                                      ProjectTechcardRow.document, ProjectTechcardRow.inputs, ProjectTechcardRow.overrides)):
        text = json.dumps([row.document, row.inputs, row.overrides], ensure_ascii=False).casefold()
        squeezed = None
        for key, quoted in needles:
            if quoted in text or (len(key) >= MIN_SUBSTRING and key in (squeezed := squeezed or "".join(text.split()))):
                found.setdefault(str(row.status), []).append(f"{row.project} поз. {row.item_index}")
                break
    return [f"ЭТК проектов, {status.lower()}: {', '.join(items[:MAX_SHOWN])}{'…' if len(items) > MAX_SHOWN else ''}"
            for status, items in sorted(found.items())]


def _reference_cells(session: Session, record_id: UUID, tab: str, ids: list[str]) -> list[str]:
    """Cells of the other bases' records that name an article or a mark of this record exactly."""
    wanted = {_fold(key) for key in ids if len(_fold(key)) >= MIN_KEY}
    if not wanted:
        return []
    tables = {**{name: row for name, row in RECORD_ROWS.items()}, **MATERIAL_ROWS, **EQUIPMENT_ROWS, "op": TechOperationRecordRow}
    result: list[str] = []
    for name, model in tables.items():
        if name == tab:
            continue
        for row in session.execute(select(model.id, model.display_text, model.fields)):
            if row.id == record_id or not isinstance(row.fields, dict):
                continue
            if any(isinstance(value, str) and _fold(value) in wanted for value in row.fields.values()):
                result.append(f"{name}|{row.display_text}")
    by_tab: dict[str, list[str]] = {}
    for item in result:
        name, _, text = item.partition("|")
        by_tab.setdefault(name, []).append(text)
    return [f"другие таблицы базы данных, «{TAB_TITLES.get(name, name)}»: {', '.join(texts[:MAX_SHOWN])}"
            f"{'…' if len(texts) > MAX_SHOWN else ''}" for name, texts in by_tab.items()]


TAB_TITLES = {
    "ter": "Терминалы", "lug": "Наконечники", "coax": "Коаксиальные разъёмы", "prov": "Монтажные провода",
    "cab_coax": "Коаксиальные кабели", "cab_multi": "Многожильные кабели", "cab_lan": "Кабели Ethernet",
    "kab_coax": "Ø коаксиальных кабелей", "kab_awg": "Ø проводов по AWG", "mat": "Расходники",
    "heat_shrink": "Термоусадка", "cov": "Оболочки", "op": "Операции",
    "ob": "Оборудование", "ob_measuring": "СИ", "ob_support": "Вспомогательное оборудование",
    "ob_applicators": "Аппликаторы", "ob_dies": "Матрицы", "ob_tools": "Инструмент",
}


def reference_usages(session: Session, record_id: UUID, tab: str, *, ids: Iterable[str], names: Iterable[str] = ()) -> list[str]:
    """The places that use the record, in words (empty — nothing uses it). `ids` — its article / mark; `names` — its
    name (a material is read by name too)."""
    ids = [key for key in ids if str(key or "").strip()]
    names = [key for key in names if str(key or "").strip()]
    every = [*ids, *names]
    places: list[str | None] = []
    link = session.scalar(select(ReferenceStockLinkRow.id).where(
        or_(ReferenceStockLinkRow.record_id == record_id, ReferenceStockLinkRow.heat_shrink_id == record_id,
            ReferenceStockLinkRow.covering_id == record_id)).limit(1))
    if link is not None:
        places.append("склад: партии, привязанные к записи (журнал «склад → база данных»)")
    places += [
        _count_place(session, "склад: партии", (StockLotRow.article, StockLotRow.name, StockLotRow.maker_article), StockLotRow,
                     every, label=StockLotRow.grn),
        _count_place(session, "склад: правила поставщиков", (SupplierItemRuleRow.article,), SupplierItemRuleRow, ids),
        _count_place(session, "приёмка: строки", (ReceivingLineRow.article, ReceivingLineRow.name), ReceivingLineRow, every,
                     label=ReceivingLineRow.legacy_id),
        _count_place(session, "выдача: строки", (FulfillmentLineRow.article, FulfillmentLineRow.name), FulfillmentLineRow, every,
                     label=FulfillmentLineRow.article),
        _count_place(session, "выдача: резервы КБ", (FulfillmentKitReserveRow.article,), FulfillmentKitReserveRow, ids, label=FulfillmentKitReserveRow.project),
        _count_place(session, "заявки", (RequestRow.design_article, RequestRow.name), RequestRow, every, label=RequestRow.name),
        _count_place(session, "снабжение: строки", (ProcurementLineRow.design_article, ProcurementLineRow.calculated_name), ProcurementLineRow,
                     every, label=ProcurementLineRow.legacy_id),
        _count_place(session, "закупки: номенклатура", (ItemRow.part_number, ItemRow.name), ItemRow, every, label=ItemRow.name),
        _count_place(session, "закупки: запросы цен", (RfqLineRow.article, RfqLineRow.name), RfqLineRow, every, label=RfqLineRow.name),
        _count_place(session, "закупки: строки УПД", (UpdLineRow.article, UpdLineRow.name), UpdLineRow, every, label=UpdLineRow.name),
    ]
    found = [place for place in places if place]
    found += _documents_place(session, every) if every else []
    found += _reference_cells(session, record_id, tab, ids)
    return found
