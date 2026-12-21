"""Port: where a record of «База данных» is used — read before the record is deleted (owner 21.12.2026: ошибочную запись
можно удалить, только если её нигде не используют).

References keeps its records; who reads them belongs to the other modules, and they read by text (article, mark, name),
not by id. So «используется» is a match of the record's identifying texts against every reader, read-only, in the
transaction of the delete. A text matches by `app.shared.text_key.canonical_key` (case folded in Python, spaces and every
dash dropped: «МГТФ-0,12» = «МГТФ 0,12»; Latin and Cyrillic look-alikes stay different), as a whole cell or as an item of a
list cell («A; B», «A/B»); in a free text (a name, a document) a key of 6+ characters also matches inside it.

Cost: every reader is ONE statement. The database normalises its column the same way (`sql_canonical`: Latin and Cyrillic
folded by explicit alphabets, spaces and dashes dropped — no `lower()`, no locale) and keeps the rows holding a key; the hits
are compared exactly here. A JSON column is filtered in SQL only on PostgreSQL and for ASCII keys (JSON text escapes
Cyrillic); any other case reads the whole table. No row cap: a short key is never a reason to keep a record forever.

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

from collections.abc import Iterable, Iterator
from typing import Any
from uuid import UUID

from sqlalchemy import Text, cast, or_, select, true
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
from app.shared.text_key import canonical_key, key_parts, lock_text_keys, sql_canonical

MIN_INSIDE = 4  # a key this long also matches inside a free text; a shorter one only as a whole token
EXACT, FREE, JSON = "exact", "free", "json"  # a cell compared as a whole / as a free text / a document

# (noun of a hit, suffix, model, label column, [(column, kind)], extra criterion) — a hit reads «noun label suffix»
READERS: list[tuple[str, str, Any, Any, list[tuple[Any, str]], Any]] = [
    ("партия", "", StockLotRow, StockLotRow.grn,
     [(StockLotRow.article, EXACT), (StockLotRow.name, FREE), (StockLotRow.maker_article, EXACT),
      (StockLotRow.supplier_article, EXACT)], None),
    ("правило поставщика", "", SupplierItemRuleRow, SupplierItemRuleRow.article, [(SupplierItemRuleRow.article, EXACT)], None),
    ("строка приёмки", "", ReceivingLineRow, ReceivingLineRow.legacy_id,
     [(ReceivingLineRow.article, EXACT), (ReceivingLineRow.name, FREE)], None),
    ("строка выдачи", "", FulfillmentLineRow, FulfillmentLineRow.article,
     [(FulfillmentLineRow.article, EXACT), (FulfillmentLineRow.name, FREE)], None),
    ("резерв КБ", "", FulfillmentKitReserveRow, FulfillmentKitReserveRow.project, [(FulfillmentKitReserveRow.article, EXACT)], None),
    ("заявка", "", RequestRow, RequestRow.name, [(RequestRow.design_article, EXACT), (RequestRow.name, FREE)], None),
    ("расчёт КП", "", CalcCompositionRow, CalcCompositionRow.project, [(CalcCompositionRow.rows, JSON)], None),
    ("строка снабжения", "", ProcurementLineRow, ProcurementLineRow.legacy_id,
     [(ProcurementLineRow.design_article, EXACT), (ProcurementLineRow.calculated_name, FREE)], None),
    ("номенклатура закупок", "", ItemRow, ItemRow.name, [(ItemRow.part_number, EXACT), (ItemRow.name, FREE)], None),
    ("псевдоним номенклатуры", "", ItemAliasRow, ItemAliasRow.alias_text, [(ItemAliasRow.alias_text, FREE)], None),
    ("запрос цен", "", RfqLineRow, RfqLineRow.name, [(RfqLineRow.article, EXACT), (RfqLineRow.name, FREE)], None),
    ("строка УПД", "", UpdLineRow, UpdLineRow.name, [(UpdLineRow.article, EXACT), (UpdLineRow.name, FREE)], None),
    ("цена закупки", "", PriceRefRow, PriceRefRow.supplier_name, [(PriceRefRow.offered_part, EXACT)], None),
    ("ручное задание", "", ManualJobRow, ManualJobRow.wire,
     [(ManualJobRow.wire, EXACT), (ManualJobRow.wire_key, EXACT), (ManualJobRow.contact, EXACT), (ManualJobRow.contact_key, EXACT)], None),
    ("наладка: справка", "", SetupReferenceRow, SetupReferenceRow.wire,
     [(SetupReferenceRow.wire, EXACT), (SetupReferenceRow.wire_key, EXACT), (SetupReferenceRow.contact, EXACT),
      (SetupReferenceRow.contact_key, EXACT)], None),
    ("наладка: настройка", "", SetupConfigurationRow, SetupConfigurationRow.wire,
     [(SetupConfigurationRow.wire, EXACT), (SetupConfigurationRow.contact, EXACT)], None),
    ("наладка: поправка станка", "", SetupMachineCorrectionRow, SetupMachineCorrectionRow.wire_key,
     [(SetupMachineCorrectionRow.wire_key, EXACT), (SetupMachineCorrectionRow.wire, EXACT)], None),
    ("наладка: скорость станка", "", MachineSpeedRow, MachineSpeedRow.wire_key, [(MachineSpeedRow.wire_key, EXACT)], None),
    ("ЭТК", ", выдана", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status == "Выдана"),
    ("ЭТК", ", черновик", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status != "Выдана"),
    ("набор КБ", "", KitsetRow, KitsetRow.project, [(KitsetRow.assemblies, JSON)], None),
    ("привязка артикулов жгута", "", HarnessComponentTemplateRow, HarnessComponentTemplateRow.code,
     [(HarnessComponentTemplateRow.article_bindings, JSON)], None),
    ("черновик генератора ЭТК", "", GeneratorDraftRow, GeneratorDraftRow.project, [(GeneratorDraftRow.payload, JSON)], None),
    ("черновик сборки ЭТК", "", AssemblyDraftRow, AssemblyDraftRow.project,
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


def _like(canon_column, key: str):
    escaped = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return canon_column.like(f"%{escaped}%", escape="\\")


_SEPARATORS = r"[\s\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\u2010-\u2015\u2212-]*"
MAX_REGEX_KEY = 60  # a longer key reads the whole table (the pattern would outgrow its use)


def _document_pattern(key: str) -> str:
    """PostgreSQL pattern for a document text: the key's characters in order with any white space / dashes between them,
    ASCII case-insensitive (`~*`) — the same match as `canonical_key` without rewriting megabytes of JSON."""
    return _SEPARATORS.join("\\" + char if not char.isalnum() else char for char in key)


def _condition(column, keys: list[str], kind: str, dialect: str):
    """Rows whose column holds a key after the same normalisation as `canonical_key` (a superset; Python decides)."""
    patterns = []
    for key in keys:
        if kind == JSON:
            if dialect != "postgresql" or not key.isascii() or len(key) > MAX_REGEX_KEY:
                # JSON text escapes Cyrillic and SQLite (tests, preview) has no regex: these read the whole table and
                # Python decides. PostgreSQL filters an ASCII key with one regex scan.
                return true()
            patterns.append(cast(column, Text).op("~*")(_document_pattern(key)))
        else:
            patterns.append(_like(sql_canonical(column, dialect), key))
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


def _scan(session: Session, dialect: str, reader, key_list: list[str], keys: set[str]) -> list[str]:
    noun, suffix, model, label, columns, extra = reader
    condition = or_(*(_condition(column, key_list, kind, dialect) for column, kind in columns))
    statement = select(label, *(column for column, _kind in columns)).select_from(model).where(condition)
    if extra is not None:
        statement = statement.where(extra)
    found = []
    for row in session.execute(statement).all():
        for (_column, kind), value in zip(columns, row[1:]):
            strings = _strings(value) if kind == JSON else (value,)
            if any(_hit(text, keys, kind != EXACT) for text in strings if text):
                found.append(f"{noun} {row[0]}{suffix}")
                break
    return found


def _reference_cells(session: Session, dialect: str, record_id: UUID, tab: str, key_list: list[str], keys: set[str]) -> list[str]:
    """Cells of the other bases' records that name an article or a mark of this record."""
    tables = {**RECORD_ROWS, **MATERIAL_ROWS, **EQUIPMENT_ROWS, "op": TechOperationRecordRow}
    result: list[str] = []
    for name, model in tables.items():
        if name == tab:
            continue
        rows = session.execute(select(model.id, model.display_text, model.fields).where(
            _condition(model.fields, key_list, JSON, dialect))).all()
        for row in rows:
            if row.id != record_id and isinstance(row.fields, dict) and any(
                    isinstance(value, str) and _hit(value, keys, False) for value in row.fields.values()):
                result.append(f"таблица «{TAB_TITLES.get(name, name)}»: {row.display_text}")
    return result


def reference_usages(session: Session, record_id: UUID, tab: str, *, ids: Iterable[str], names: Iterable[str] = ()) -> list[str]:
    """The places that use the record, one hit each, named by their own names («партия FRX.26.0000042», «ЭТК 713К.4 поз. КБ1,
    выдана», «заявка …»); empty — nothing uses it. `ids` — its articles / mark; `names` — its name (a material is read by
    name too). Takes the keys' advisory locks first (see `lock_text_keys`)."""
    ids = [key for key in ids if str(key or "").strip()]
    names = [key for key in names if str(key or "").strip()]
    every = [*ids, *names]
    lock_text_keys(session, every)
    keys = {key for raw in every for key in key_parts(raw)}
    id_keys = {key for raw in ids for key in key_parts(raw)}
    places: list[str] = []
    if session.scalar(select(ReferenceStockLinkRow.id).where(
            or_(ReferenceStockLinkRow.record_id == record_id, ReferenceStockLinkRow.heat_shrink_id == record_id,
                ReferenceStockLinkRow.covering_id == record_id)).limit(1)) is not None:
        places.append("журнал «склад → база данных» (партии, привязанные к записи)")
    if not keys:
        return places
    dialect = session.get_bind().dialect.name
    key_list = sorted(keys)
    for reader in READERS:
        places += _scan(session, dialect, reader, key_list, keys)
    if id_keys:
        places += _reference_cells(session, dialect, record_id, tab, sorted(id_keys), id_keys)
    return places
