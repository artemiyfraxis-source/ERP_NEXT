"""«Где используется» — what the «В архив» window of a «База данных» record shows before the confirmation (owner 21.12.2026
via L15). INFORMATION, NOT A GATE: archiving deletes nothing and whatever names the record keeps resolving it, so a place
this search misses costs nothing; the search is simple and honest instead of clever.

References keep their records; the other modules name them by TEXT (article, mark, name), not by id. A place uses the
record when one of its texts names the record's article / mark (any cell named like an article, the mark of a cable) or
its name (a material). Compared in Python by `canonical_key`: the key the ETK build finds a tube by (`etk_heat_shrink.material_key`: `casefold`, ё = е), white space and
every dash dropped («43030-0001» = «430300001», «МГТФ-0,12» = «МГТФ 0,12»); Latin and Cyrillic look-alikes stay different.
An article cell may hold a list («A; B», «A/B», «A, B»): each item counts. In a free text (a name, a document) a key of
6+ characters also counts inside it; a material's name is compared whole, never cut into parts.

Read-only, one plain SELECT per reader, no lock and no SQL normalisation; bounded in time (`BUDGET_S`, and a statement
timeout on PostgreSQL): past it, or on any failure, the answer says `complete: false` with what was found so far.

READERS: склад — партии (артикул, наименование, артикул производителя и поставщика), журнал «склад → база данных» по id
записи, правила поставщиков; приёмка — строки; выдача — строки, резервы КБ; заявки; строки расчёта КП; снабжение — строки;
закупки — номенклатура, псевдонимы, запросы цен, строки УПД, цены; производство — ручные задания (провод, контакт);
наладка — справки, настройки, поправки и скорости станков; ЭТК проектов, выданные и черновики (документ, исходные данные,
правки); наборы КБ; привязки артикулов жгутов (`article_bindings`); черновики генератора и сборки; ячейки записей других
баз. Only for «Термоусадка» and «Оболочки» (`MATERIAL_READERS`): the harness drawings of the positions with their saved versions and the
operation templates with their drafts; an ETK also names a tube by its id (`shrinkRequirements[].reference_id`).
The delete of such a record (`every_place`) IS a gate: the same readers, to the end, without the budget.
Not read (history, or no text of these bases): ревизии ЭТК, готовая продукция и отгрузки, журналы станков и
разделения артикулов, задания печати и профили маркировки, реестр СИ, свободный текст шаблонов карточек операций."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable, Iterator
from math import inf
from time import monotonic
from typing import Any
from uuid import UUID

from sqlalchemy import and_, or_, select, text

from app.modules.equipment_setup.setup_model_infrastructure import SetupConfigurationRow, SetupMachineCorrectionRow, SetupReferenceRow
from app.modules.fulfillment.infrastructure import FulfillmentKitReserveRow, FulfillmentLineRow
from app.modules.procurement.infrastructure import ProcurementLineRow
from app.modules.production.machine_history import MachineSpeedRow
from app.modules.production.manual_jobs import ManualJobRow, number_text
from app.modules.purchasing.infrastructure import ItemAliasRow, ItemRow, PriceRefRow, RfqLineRow, UpdLineRow
from app.modules.receiving.infrastructure import ReceivingLineRow
from app.modules.references.application import open_tables
from app.modules.references.cables import cable_mark
from app.modules.references.domain import CABLE_TABS, MATERIAL_CATALOG_TABS, MATERIAL_TABS, TechOperationRecord
from app.modules.references.infrastructure import (
    EQUIPMENT_ROWS, MATERIAL_ROWS, RECORD_ROWS, ReferenceStockLinkRow, TechOperationRecordRow,
)
from app.modules.requests.infrastructure import CalcCompositionRow, RequestRow
from app.modules.techcards.assembly_drafts_infrastructure import AssemblyDraftRow
from app.modules.techcards.etk_heat_shrink import material_key
from app.modules.techcards.generator_drafts_infrastructure import GeneratorDraftRow
from app.modules.techcards.harness.schema import HARNESS_CONTENT_TYPE, HARNESS_UNLINKED_CONTENT_TYPE
from app.modules.techcards.harness_infrastructure import HarnessComponentTemplateRow, HarnessRevisionRow
from app.modules.techcards.infrastructure import OperationCardDraftRow, OperationCardTemplateRow, ProjectTechcardRow
from app.modules.techcards.kitset_infrastructure import KitDocumentRow, KitsetRow
from app.modules.warehouse.infrastructure import StockLotRow, SupplierItemRuleRow
from app.workflows.search_api import DB_TAB_PLACES

logger = logging.getLogger(__name__)

BUDGET_S = 2.0  # past it the window says «не удалось проверить всё» — archiving is allowed either way
SHOWN = 12  # the places named in the answer; the rest is a number («и ещё N»)
MIN_INSIDE = 6  # a key this long also counts inside a free text; a shorter one only as a whole cell / list item
# a cell compared as a whole / as a free text / a document / a document kept as its bytes
EXACT, FREE, JSON, BYTES = "exact", "free", "json", "bytes"

_STRIP = re.compile(r"[\s\-\u2010-\u2015\u2212]")
_PARTS = re.compile(r"[;/|\n\r]|,\s")
_ITEMS = re.compile(r"[;|\n\r]|,\s")  # the items of a list of names: «ТУТ 4/2» is one name, its «/» divides nothing
_ARTICLE_CELL = re.compile(r"артикул|article|part.?n(?:o|um)|партномер", re.IGNORECASE)


def canonical_key(value: object) -> str:
    return _STRIP.sub("", material_key(value))


def key_parts(value: object) -> set[str]:
    """The keys a cell holds: the whole cell and each item of a list («A; B», «A/B», «A, B»); empty ones dropped."""
    raw = str(value or "")
    parts = {canonical_key(raw), *(canonical_key(part) for part in _PARTS.split(raw))}
    parts.discard("")
    return parts


def record_keys(record: TechOperationRecord) -> tuple[set[str], set[str]]:
    """(article / mark keys, name keys) the other modules name the record by: every filled cell named like an article
    (reel, bag, maker, supplier…), the mark of a cable, the name of a material (whole)."""
    ids = {key for name, value in record.fields.items() if _ARTICLE_CELL.search(str(name)) for key in key_parts(value)}
    if record.tab in CABLE_TABS:
        ids |= key_parts(cable_mark(record))
    names = {canonical_key(record.fields.get("Наименование"))} if record.tab in MATERIAL_TABS else set()
    names.discard("")
    return ids, names


_KEY_CELLS = ("terArticle", "coaxArticle", "Артикул", "Марка")


def key_text(record: TechOperationRecord) -> str:
    """What the shop calls the record: its article / mark as typed, else its name."""
    return next((str(record.fields.get(name) or "").strip() for name in _KEY_CELLS if str(record.fields.get(name) or "").strip()),
                record.display_text)


def names_record(value: Any, ids: set[str], names: set[str]) -> bool:
    """A document (any JSON: dict, list, text) names the record — the same match as «Где используется»."""
    return any(_hit(text, ids, names, True) for text in _strings(value) if text)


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
    ("строка снабжения", "", ProcurementLineRow, ProcurementLineRow.legacy_id,
     [(ProcurementLineRow.design_article, EXACT), (ProcurementLineRow.calculated_name, FREE)], None),
    ("номенклатура закупок", "", ItemRow, ItemRow.name, [(ItemRow.part_number, EXACT), (ItemRow.name, FREE)], None),
    ("псевдоним номенклатуры", "", ItemAliasRow, ItemAliasRow.alias_text, [(ItemAliasRow.alias_text, FREE)], None),
    ("запрос цен", "", RfqLineRow, RfqLineRow.name, [(RfqLineRow.article, EXACT), (RfqLineRow.name, FREE)], None),
    ("строка УПД", "", UpdLineRow, UpdLineRow.name, [(UpdLineRow.article, EXACT), (UpdLineRow.name, FREE)], None),
    ("цена закупки", "", PriceRefRow, PriceRefRow.supplier_name, [(PriceRefRow.offered_part, EXACT)], None),
    ("ручное задание", "", ManualJobRow, ManualJobRow.number,
     [(ManualJobRow.wire, EXACT), (ManualJobRow.wire_key, EXACT), (ManualJobRow.contact, EXACT), (ManualJobRow.contact_key, EXACT)], None),
    ("наладка: справка", "", SetupReferenceRow, SetupReferenceRow.wire,
     [(SetupReferenceRow.wire, EXACT), (SetupReferenceRow.wire_key, EXACT), (SetupReferenceRow.contact, EXACT),
      (SetupReferenceRow.contact_key, EXACT)], None),
    ("наладка: настройка", "", SetupConfigurationRow, SetupConfigurationRow.wire,
     [(SetupConfigurationRow.wire, EXACT), (SetupConfigurationRow.contact, EXACT)], None),
    ("наладка: поправка станка", "", SetupMachineCorrectionRow, SetupMachineCorrectionRow.wire_key,
     [(SetupMachineCorrectionRow.wire_key, EXACT), (SetupMachineCorrectionRow.wire, EXACT)], None),
    ("наладка: скорость станка", "", MachineSpeedRow, MachineSpeedRow.wire_key, [(MachineSpeedRow.wire_key, EXACT)], None),
    ("набор КБ", "", KitsetRow, KitsetRow.project, [(KitsetRow.assemblies, JSON)], None),
    ("ЭТК", ", выдана", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status == "Выдана"),
    ("ЭТК", ", черновик", ProjectTechcardRow, ProjectTechcardRow.project + " поз. " + ProjectTechcardRow.item_index,
     [(ProjectTechcardRow.document, JSON), (ProjectTechcardRow.inputs, JSON), (ProjectTechcardRow.overrides, JSON)],
     ProjectTechcardRow.status != "Выдана"),
    ("привязка артикулов жгута", "", HarnessComponentTemplateRow, HarnessComponentTemplateRow.code,
     [(HarnessComponentTemplateRow.article_bindings, JSON)], None),
    ("расчёт КП", "", CalcCompositionRow, CalcCompositionRow.project, [(CalcCompositionRow.rows, JSON)], None),
    ("черновик генератора ЭТК", "", GeneratorDraftRow, GeneratorDraftRow.project, [(GeneratorDraftRow.payload, JSON)], None),
    ("черновик сборки ЭТК", "", AssemblyDraftRow, AssemblyDraftRow.project,
     [(AssemblyDraftRow.draft_config, JSON), (AssemblyDraftRow.final_config, JSON)], None),
]

MATERIAL_READERS: list[tuple[str, str, Any, Any, list[tuple[Any, str]], Any]] = [
    ("чертёж жгута", "", KitDocumentRow, KitDocumentRow.project + " поз. " + KitDocumentRow.item_index,
     [(KitDocumentRow.content, BYTES)], KitDocumentRow.content_type.in_((HARNESS_CONTENT_TYPE, HARNESS_UNLINKED_CONTENT_TYPE))),
    ("шаблон операции", "", OperationCardTemplateRow, OperationCardTemplateRow.code,
     [(OperationCardTemplateRow.document, JSON), (OperationCardTemplateRow.raw_rows, JSON), (OperationCardTemplateRow.edited, JSON)], None),
    ("черновик шаблона операции", "", OperationCardDraftRow, OperationCardDraftRow.name, [(OperationCardDraftRow.rows, JSON)], None),
    # «Вернуть версию» brings any of them back: an older drawing names its coverings too
    ("прежняя версия чертежа жгута", "", HarnessRevisionRow, KitDocumentRow.project + " поз. " + KitDocumentRow.item_index,
     [(HarnessRevisionRow.content, BYTES)],
     and_(HarnessRevisionRow.document_id == KitDocumentRow.id, HarnessRevisionRow.content.is_distinct_from(KitDocumentRow.content))),
]

# The tab titles «Глобальный поиск» already names the bases by (one source), plus the bases it does not list.
TAB_TITLES = {tab: label for tab, (_screen, label, _key) in DB_TAB_PLACES.items()} | {
    "mat": "Расходники", "kab_coax": "Ø коаксиальных кабелей", "kab_awg": "Ø проводов по AWG"}


_LABELS = {ManualJobRow: number_text}  # a place named the way its own screen names it («РЗ-000012»), not by a raw column


class _OutOfTime(Exception):
    pass


def _document(content: bytes | None) -> Any:
    """A document kept as its bytes; one that is not JSON — its text, so it still counts as a place."""
    try:
        return json.loads(content or b"null")
    except ValueError:
        return bytes(content or b"").decode("utf-8", errors="replace")


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


def _hit(value: object, ids: set[str], names: set[str], free: bool) -> bool:
    whole = canonical_key(value)
    if whole in names or key_parts(value) & ids:
        return True
    return free and any(len(key) >= MIN_INSIDE and key in whole for key in (*ids, *names))


def _rows(session, statement, deadline: float) -> Iterator[Any]:
    for number, row in enumerate(session.execute(statement.execution_options(yield_per=500))):
        if number % 200 == 0 and monotonic() > deadline:
            raise _OutOfTime
        yield row


def _scan(session, reader, ids: set[str], names: set[str], deadline: float) -> Iterator[str]:
    noun, suffix, model, label, columns, extra = reader
    statement = select(label, *(column for column, _kind in columns)).select_from(model)
    if extra is not None:
        statement = statement.where(extra)
    for row in _rows(session, statement, deadline):
        for (_column, kind), value in zip(columns, row[1:]):
            if kind == BYTES:
                value = _document(value)
            texts: Iterable[str] = _strings(value) if kind in (JSON, BYTES) else (value,)
            if any(_hit(item, ids, names, kind != EXACT) for item in texts if item):
                yield f"{noun} {_LABELS.get(model, str)(row[0])}{suffix}"
                break


def _other_bases(session, record: TechOperationRecord, ids: set[str], names: set[str], deadline: float) -> Iterator[str]:
    """Cells of the other bases' records that name an article or a mark of this record (a connector «под кабель», a row of
    the cable Ø table, an equipment cell). `names` — of a heat-shrink or a covering: a cell, or an item of its list, that is the
    record's name; such a record often has no article. The «Наименование» of a row of these two tables is that row's own name,
    not a use of this one: a duplicate names nobody."""
    tables = {**RECORD_ROWS, **MATERIAL_ROWS, **EQUIPMENT_ROWS, "op": TechOperationRecordRow}
    for name, model in tables.items():
        statement = select(model.id, model.display_text, model.fields)
        if model is TechOperationRecordRow:
            statement = statement.where(TechOperationRecordRow.tab == "op")
        for row in _rows(session, statement, deadline):
            if row.id != record.id and isinstance(row.fields, dict) and any(
                    isinstance(value, str) and (_hit(value, ids, names, False) or names and any(canonical_key(item) in names for item in _ITEMS.split(value)))
                    for cell, value in row.fields.items() if not (names and name in MATERIAL_ROWS and cell == "Наименование")):
                yield f"таблица «{TAB_TITLES.get(name, name)}»: {row.display_text}"


def _places(session, record: TechOperationRecord, deadline: float, found: list[str]) -> None:
    if session.scalar(select(ReferenceStockLinkRow.id).where(
            or_(ReferenceStockLinkRow.record_id == record.id, ReferenceStockLinkRow.heat_shrink_id == record.id,
                ReferenceStockLinkRow.covering_id == record.id)).limit(1)) is not None:
        found.append("журнал «склад → база данных» (партии, привязанные к записи)")
    ids, names = record_keys(record)
    if not ids and not names:
        return
    material = record.tab in MATERIAL_CATALOG_TABS
    named = ids | {canonical_key(record.id)} if material else ids
    for reader in (*READERS, *(MATERIAL_READERS if material else ())):
        found.extend(_scan(session, reader, named, names, deadline))
    if ids or material:
        found.extend(_other_bases(session, record, ids, names if material else set(), deadline))


def every_place(record: TechOperationRecord, uow: Any) -> list[str]:
    """Every place that names the record, for its delete: read to the end on the command's own transaction; a failure is
    a failure, never «не найдено»."""
    found: list[str] = []
    _places(uow.session, record, inf, found)
    return list(dict.fromkeys(found))


def record_usage(record_id: UUID, uow_factory: Callable[[], Any], *, budget: float | None = None) -> dict[str, Any]:
    """{places: the first `SHOWN` places by their own names («партия FRX.26.0000042», «ЭТК 713К.4 поз. КБ1, выдана»),
    total: how many found, complete: the search went through every reader in time}. LookupError — no such record."""
    budget = BUDGET_S if budget is None else budget
    found: list[str] = []
    complete = True
    with uow_factory() as uow:
        open_tables(uow)
        record = uow.tech_operations.get(record_id)
        if record is None:
            raise LookupError("Запись справочника не найдена")
        session = uow.session
        try:
            if session.get_bind().dialect.name == "postgresql":  # one slow statement cannot outlast the budget
                session.execute(text(f"SET LOCAL statement_timeout = {max(1, int(max(budget, 0.001) * 1000))}"))
            _places(session, record, monotonic() + budget, found)
        except _OutOfTime:
            complete = False
        except Exception:  # information only: a failure is said on screen, archiving stays possible
            logger.exception("«Где используется» для записи %s не досчитано", record_id)
            complete = False
    unique = list(dict.fromkeys(found))
    return {"places": unique[:SHOWN], "total": len(unique), "complete": complete}
