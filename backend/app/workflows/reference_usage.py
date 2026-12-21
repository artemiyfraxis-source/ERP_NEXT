"""Port: where a record of «База данных» is used — read before the record is deleted (owner 21.12.2026: ошибочную запись
можно удалить, только если её нигде не используют).

References keeps its records; who reads them belongs to the other modules, and they read by text (article, mark, name),
not by id. So «используется» is a match of the record's identifying texts against every reader, read-only, in the
transaction of the delete. A text matches by `app.shared.text_key.canonical_key` (case folded in Python, spaces and every
dash dropped: «МГТФ-0,12» = «МГТФ 0,12»; Latin and Cyrillic look-alikes stay different), as a whole cell or as an item of a
list cell («A; B», «A/B»); in a free text (a name, a document) a key of 6+ characters also matches inside it.

Cost: every reader is ONE statement filtered in SQL by the longest letters-and-digits run of a key (`lower(col) LIKE`; a
non-ASCII run by its usual spellings), then the few hits are compared exactly here. More than `CAP` hits in a reader are
refused as «слишком много возможных совпадений» — a refusal, never a pass.

READERS (what a future action resolves by this text blocks; pure history does not):
  read: склад — партии (артикул, наименование, артикул производителя, артикул поставщика), журнал «склад → база данных» по
  id записи, правила поставщиков; приёмка — строки; выдача — строки, резервы КБ; заявки; строки расчёта КП (ещё не
  заявки); снабжение — строки; закупки — номенклатура, её псевдонимы, запросы цен, строки УПД, цены; производство —
  ручные задания (провод, контакт); наладка — справки по проводу и контакту, поправки и скорости станков (по проводу); ЭТК
  проектов, выданные и черновики (документ, исходные данные, правки); наборы КБ (`techcard_kitsets`, компоненты); привязки
  артикулов жгутов (`techcard_harness_revisions`); черновики генератора и сборки; ячейки записей других баз.
  history-only (declared): ревизии ЭТК (хранят выданное), готовая продукция и отгрузки (артикул изделия, не записи базы),
  `warehouse_article_split_log` (журнал), `production_crimp_records` (журнал станка), `purchasing_order_facts` и
  `procurement_stock_covers` (без текста артикула), задания печати и профили маркировки (бинарные этикетки и геометрия),
  `production_instruments` (реестр СИ — не эти базы), свободный текст шаблонов карточек операций."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator
from typing import Any
from uuid import UUID

from sqlalchemy import Text, cast, func, or_, select
from sqlalchemy.orm import Session

from app.modules.equipment_setup.setup_model_infrastructure import SetupConfigurationRow, SetupMachineCorrectionRow, SetupReferenceRow
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentLineRow
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.production.machine_history import MachineSpeedRow
from app.modules.production.manual_jobs import ManualJobRow
from app.modules.purchasing.infrastructure import ItemAliasRow, ItemRow, PriceRefRow, RfqLineRow, UpdLineRow
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.references.infrastructure import (
    EQUIPMENT_ROWS, MATERIAL_ROWS, RECORD_ROWS, ReferenceStockLinkRow, TechOperationRecordRow,
)
from app.modules.requests.infrastructure import CalcCompositionRow, RequestRow
from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.modules.techcards.harness_infrastructure import HarnessComponentTemplateRow
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitset_infrastructure import KitsetRow
from app.modules.warehouse.infrastructure import StockLotRow, SupplierItemRuleRow
from app.shared.text_key import canonical_key, key_parts, lock_text_keys

CAP = 5000  # hits one reader may return before the answer is «too many, refuse»
MIN_INSIDE = 6  # a key this long also matches inside a free text
MAX_SHOWN = 3  # examples named in a place
EXACT, FREE, JSON = "exact", "free", "json"  # a cell compared as a whole / as a free text / a document

# (place, model, label column, [(column, kind)], extra criterion)
READERS: list[tuple[str, Any, Any, list[tuple[Any, str]], Any]] = [
    ("склад: партии", StockLotRow, StockLotRow.grn,
     [(StockLotRow.article, EXACT), (StockLotRow.name, FREE), (StockLotRow.maker_article, EXACT),
      (StockLotRow.supplier_article, EXACT)], None),
    ("склад: правила поставщиков", SupplierItemRuleRow, SupplierItemRuleRow.article, [(SupplierItemRuleRow.article, EXACT)], None),
    ("приёмка: строки", ReceivingLineRow, ReceivingLineRow.legacy_id,
     [(ReceivingLineRow.article, EXACT), (ReceivingLineRow.name, FREE)], None),
    ("выдача: строки", FulfillmentLineRow, FulfillmentLineRow.article,
     [(FulfillmentLineRow.article, EXACT), (FulfillmentLineRow.name, FREE)], None),
    ("выдача: резервы КБ", FulfillmentKitReserveRow, FulfillmentKitReserveRow.project, [(FulfillmentKitReserveRow.article, EXACT)], None),
    ("заявки", RequestRow, RequestRow.name, [(RequestRow.design_article, EXACT), (RequestRow.name, FREE)], None),
    ("расчёты КП: строки", CalcCompositionRow, CalcCompositionRow.project, [(CalcCompositionRow.rows, JSON)], None),
    ("снабжение: строки", ProcurementLineRow, ProcurementLineRow.legacy_id,
     [(ProcurementLineRow.design_article, EXACT), (ProcurementLineRow.calculated_name, FREE)], None),
    ("закупки: номенклатура", ItemRow, ItemRow.name, [(ItemRow.part_number, EXACT), (ItemRow.name, FREE)], None),
    ("закупки: псевдонимы номенклатуры", ItemAliasRow, ItemAliasRow.alias_text, [(ItemAliasRow.alias_text, FREE)], None),
    ("закупки: запросы цен", RfqLineRow, RfqLineRow.name, [(RfqLineRow.article, EXACT), (RfqLineRow.name, FREE)], None),
    ("закупки: строки УПД", UpdLineRow, UpdLineRow.name, [(UpdLineRow.article, EXACT), (UpdLineRow.name, FREE)], None),
    ("закупки: цены", PriceRefRow, PriceRefRow.supplier_name, [(PriceRefRow.offered_part, EXACT)], None),
    ("производство: ручные задания", ManualJobRow, ManualJobRow.wire,
     [(ManualJobRow.wire, EXACT), (ManualJobRow.wire_key, EXACT), (ManualJobRow.contact, EXACT), (ManualJobRow.contact_key, EXACT)], None),
    ("наладка: справки по проводу и контакту", SetupReferenceRow, SetupReferenceRow.wire,
     [(SetupReferenceRow.wire, EXACT), (SetupReferenceRow.wire_key, EXACT), (SetupReferenceRow.contact, EXACT),
      (SetupReferenceRow.contact_key, EXACT)], None),
    ("наладка: настройки станков", SetupConfigurationRow, SetupConfigurationRow.wire,
     [(SetupConfigurationRow.wire, EXACT), (SetupConfigurationRow.contact, EXACT)], None),
    ("наладка: поправки станков", SetupMachineCorrectionRow, SetupMachineCorrectionRow.wire_key, [(SetupMachineCorrectionRow.wire_key, EXACT), (SetupMachineCorrectionRow.wire, EXACT)], None),
    ("наладка: скорости станков", MachineSpeedRow, MachineSpeedRow.wire_key, [(MachineSpeedRow.wire_key, EXACT)], None),
    ("ЭТК проектов, выдана", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status == "Выдана"),
    ("ЭТК проектов, черновик", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status != "Выдана"),
    ("наборы КБ", KitsetRow, KitsetRow.project, [(KitsetRow.assemblies, JSON)], None),
    ("привязки артикулов жгутов", HarnessComponentTemplateRow, HarnessComponentTemplateRow.code, [(HarnessComponentTemplateRow.article_bindings, JSON)], None),
    ("черновики генератора ЭТК", GeneratorDraftRow, GeneratorDraftRow.project, [(GeneratorDraftRow.payload, JSON)], None),
    ("черновики сборки ЭТК", AssemblyDraftRow, AssemblyDraftRow.project,
     [(AssemblyDraftRow.draft_config, JSON), (AssemblyDraftRow.final_config, JSON)], None),
]

TAB_TITLES = {
    "ter": "Терминалы", "lug": "Наконечники", "coax": "Коаксиальные разъёмы", "prov": "Монтажные провода",
    "cab_coax": "Коаксиальные кабели", "cab_multi": "Многожильные кабели", "cab_lan": "Кабели Ethernet",
    "kab_coax": "Ø коаксиальных кабелей", "kab_awg": "Ø проводов по AWG", "mat": "Расходники",
    "heat_shrink": "Термоусадка", "cov": "Оболочки", "op": "Операции",
    "ob": "Оборудование", "ob_measuring": "СИ", "ob_support": "Вспомогательное оборудование",
    "ob_applicators": "Аппликаторы", "ob_dies": "Матрицы", "ob_tools": "Инструмент",
}


def _run(raw: str) -> str:
    runs = re.findall(r"[^\W_]+", raw)
    return max(runs, key=len) if runs else ""


def _prefilter(column, runs: list[str], *, document: bool):
    """SQL candidates: a column holding one of the runs, whatever its case. ASCII is lowered by the database (exact for
    ASCII in any locale); a non-ASCII run is matched by its usual spellings, and in a JSON column also as it is escaped."""
    target = cast(column, Text) if document else column
    patterns = []
    for run in runs:
        if run.isascii():
            patterns.append(func.lower(target).like(f"%{run.lower()}%"))
            continue
        for form in {run, run.lower(), run.upper(), run.capitalize(), run.title(), run.casefold()}:
            patterns.append(target.like(f"%{form}%"))
            if document:
                patterns.append(target.like(f"%{json.dumps(form)[1:-1]}%"))
    return or_(*patterns)


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _hit(text: object, keys: set[str], free: bool) -> bool:
    if key_parts(text) & keys:
        return True
    if not free:
        return False
    whole = canonical_key(text)
    return any(len(key) >= MIN_INSIDE and key in whole for key in keys)


def _shown(items: list[str], more: bool) -> str:
    return ", ".join(items[:MAX_SHOWN]) + ("…" if more or len(items) > MAX_SHOWN else "")


def _scan(session: Session, place: str, model, label, columns, extra, runs: list[str], keys: set[str]) -> str | None:
    condition = or_(*(_prefilter(column, runs, document=kind == JSON) for column, kind in columns))
    statement = select(label, *(column for column, _kind in columns)).select_from(model).where(condition)
    if extra is not None:
        statement = statement.where(extra)
    rows = session.execute(statement.limit(CAP + 1)).all()
    if len(rows) > CAP:
        return f"{place}: слишком много возможных совпадений — проверьте вручную"
    found = []
    for row in rows:
        for (_column, kind), value in zip(columns, row[1:]):
            strings = _strings(value) if kind == JSON else (value,)
            if any(_hit(text, keys, kind != EXACT) for text in strings if text):
                found.append(str(row[0]))
                break
    return f"{place}: {_shown(found, False)}" if found else None


def _reference_cells(session: Session, record_id: UUID, tab: str, runs: list[str], keys: set[str]) -> list[str]:
    """Cells of the other bases' records that name an article or a mark of this record."""
    tables = {**RECORD_ROWS, **MATERIAL_ROWS, **EQUIPMENT_ROWS, "op": TechOperationRecordRow}
    result: list[str] = []
    for name, model in tables.items():
        if name == tab:
            continue
        statement = select(model.id, model.display_text, model.fields).where(
            _prefilter(model.fields, runs, document=True)).limit(CAP + 1)
        rows = session.execute(statement).all()
        if len(rows) > CAP:
            result.append(f"другие таблицы базы данных, «{TAB_TITLES.get(name, name)}»: слишком много возможных совпадений")
            continue
        texts = [str(row.display_text) for row in rows if row.id != record_id and isinstance(row.fields, dict)
                 and any(isinstance(value, str) and _hit(value, keys, False) for value in row.fields.values())]
        if texts:
            result.append(f"другие таблицы базы данных, «{TAB_TITLES.get(name, name)}»: {_shown(texts, False)}")
    return result


def reference_usages(session: Session, record_id: UUID, tab: str, *, ids: Iterable[str], names: Iterable[str] = ()) -> list[str]:
    """The places that use the record, in words (empty — nothing uses it). `ids` — its articles / mark; `names` — its
    name (a material is read by name too). Takes the keys' advisory locks first (see `lock_text_keys`)."""
    ids = [key for key in ids if str(key or "").strip()]
    names = [key for key in names if str(key or "").strip()]
    every = [*ids, *names]
    lock_text_keys(session, every)
    all_keys = {key for raw in every for key in key_parts(raw)}
    id_keys = {key for raw in ids for key in key_parts(raw)}
    places: list[str] = []
    if session.scalar(select(ReferenceStockLinkRow.id).where(
            or_(ReferenceStockLinkRow.record_id == record_id, ReferenceStockLinkRow.heat_shrink_id == record_id,
                ReferenceStockLinkRow.covering_id == record_id)).limit(1)) is not None:
        places.append("склад: партии, привязанные к записи (журнал «склад → база данных»)")
    if not all_keys:
        return places
    runs = sorted({run for raw in every if (run := _run(raw))})
    if not runs:
        return [*places, "у записи нет ни букв, ни цифр в артикуле и названии — проверить, где она используется, нечем"]
    id_runs = sorted({run for raw in ids if (run := _run(raw))})
    for place, model, label, columns, extra in READERS:
        found = _scan(session, place, model, label, columns, extra, runs, all_keys)
        if found:
            places.append(found)
    if id_keys and id_runs:
        places += _reference_cells(session, record_id, tab, id_runs, id_keys)
    return places
