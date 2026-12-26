from .equipment_catalogs import CATALOG_COLUMNS
from .domain import EQUIPMENT_TABS, MATERIAL_TABS, MATERIAL_CATALOG_TABS
"""HTTP contract for editable maps and the technology catalog."""

from collections.abc import Callable
from dataclasses import replace
import logging
from datetime import datetime
from typing import Annotated, Any, Literal, Sequence

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.shared.clock import shop_now
from app.workflows.stock_article import read_stock_article
from app.workflows.terminal_groups import terminal_groups
from app.workflows.equipment_instruments import instrument_passports
from app.shared.http_auth import (
    Principal, references_edit_principal, references_import_principal, references_maps_edit_principal,
    references_maps_view_principal, references_view_principal, refuse_api_tokens, require_section,
)

from .add_rights import may_rename, refuse_moves, refuse_renames, references_add_principal

from .application import (
    ColumnCommand, CreateRecordCommand, EditRecordCommand, FieldEdit, ReferencePair, ReplaceMapsCommand, ReplaceSnapshotCommand, TechRecordInput,
    SetCoaxDiametersCommand, SetCoveringGroupCommand, StaleRecordError, UnitOfWork, create_record, edit_record, list_cables,
    SaveColumnViewCommand, ViewColumn, column_views, save_column_view, material_columns, removed_columns,
    SnapshotReplaceResult, replace_maps, replace_snapshot_report, add_column, custom_columns, remove_column, set_coax_diameters, set_covering_group, coverings_catalog,
)
from .application import MoveRecordCommand, NewDiameters, NewHookup, archived_operation_facts, family_member, move_record, operation_code
from .application import connectors_of_mark, existing_record, part_switch, shown_map
from .application import RecordArchiveCommand, RecordArchiveConflict, archived_record_facts, set_record_archived
from .application import archived_record_reasons, bring_up_to_date_plan, open_tables, resolvable_records
from .domain import ARCHIVABLE_TABS
from .infrastructure import BUSY_REASON, MapsChangedError, lock_busy
from .domain import archive_key, cable_key, map_changes_answer
from .lugs import lug_columns, ter_kind_of
from .crimps import change_target, change_terminal, crimp_codes, crimp_overview, crimp_targets
from .equipment import EXTRA_KEYS, next_instance_inventory, next_model_inventory, next_row_number
from .application import LinkStockCommand, link_stock_article, stock_links
from .application import (
    equipment_links_report, equipment_models, equipment_shown_ids, set_equipment_model, set_equipment_role,
    set_equipment_serves, set_equipment_shown, equipment_technician_ids, set_equipment_setup_by,
    equipment_screen_groups, set_equipment_screen_group,
)
from .application import (
    CableCatalog, duplicate_equipment, SaveGaugeCommand, SaveHookupCommand, cable_catalog, coax_dia_rows, delete_gauge,
    import_coax_cards, import_coax_names, save_gauge, save_hookup,
)
from .cable_structure import (
    LAYER_LABELS, CoaxCard, HookupWire, WireGauge, parse_hookup, type_card,
)
from .cables import CONNECTOR_FIELDS, DIAMETERS, CableKind, CableRow, cable_counts, cable_mark, cable_rows, compatible_connectors, diameter_index
from .domain import (
    CABLE_COLUMNS, CABLE_KIND_BY_TAB, CABLE_TABS, TERMINAL_TABS, cable_list_own, cable_tab, tab_family, ter_tab,
    BASE_COLUMNS, COAX_DROPPED_COLUMNS, MAX_ROW_EDITS, VIEW_ONLY_BASES, ReferenceKind, ReferenceValidationError, TechOperationRecord,
    StockLinkEntry, TechOperationTab,
)
from .technology import (
    TECH_SNAPSHOT_SCHEMA_VERSION,
    CrimpedWire,
    TerminalRecord,
    is_coax_cable_column,
    fold_wire_section,
    import_supplymap_snapshot,
    normalize_terminal_fields,
    resolve_terminal,
    schema_keys,
    terminal_card,
    wire_section,
    wires_by_contact,
)


_log = logging.getLogger(__name__)

class Refusal(HTTPException):
    """A refusal with more than its words: `detail` stays the text every screen shows, `body` stands beside it in the
    answer (`existing` — the row that is there; `connectors`; `changed`). A handler that knows only HTTPException answers
    the words alone."""

    def __init__(self, status_code: int, detail: str, body: dict) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.body = body


class ReferenceRoute(APIRoute):
    def get_route_handler(self) -> Callable:
        handle = super().get_route_handler()

        async def explained(request: Request):
            try:
                return await handle(request)
            except Refusal as refusal:
                return JSONResponse(status_code=refusal.status_code, content={**refusal.body, "detail": refusal.detail})

        return explained


router = APIRouter(prefix="/api/references", tags=["references"], route_class=ReferenceRoute)


class PairPayload(BaseModel):
    # A wholly empty row is dropped on save (References.gs saveReferences, RF-2), a half-filled one is refused by name.
    key: str = Field(default="", max_length=2048)
    value: str = Field(default="", max_length=512)


class LoadedMapsPayload(BaseModel):
    """The rows the screen was given (GET /maps, or the answer of its last save), as they came."""
    suppliers: list[PairPayload] = Field(max_length=10_000)
    countries: list[PairPayload] = Field(max_length=10_000)


class MapsPayload(BaseModel):
    suppliers: list[PairPayload] = Field(max_length=5000)
    countries: list[PairPayload] = Field(max_length=5000)
    gost_awg: list[PairPayload] = Field(max_length=500)
    # Not sent (a page open since before 27.12.2026) — the rows stored and not sent are kept: that page may not know them.
    loaded: LoadedMapsPayload | None = None


class TechRecordPayload(BaseModel):
    tab: TechOperationTab
    display_text: str = Field(min_length=1, max_length=2000)
    search_text: str = Field(default="", max_length=5000)
    source_sheet: str = Field(default="", max_length=255)
    sort_key: str = Field(default="", max_length=2000)
    fields: dict[str, str] = Field(default_factory=dict)


class SnapshotPayload(BaseModel):
    schema_version: int = Field(ge=1)
    source_updated_at: datetime | None = None
    records: list[TechRecordPayload] = Field(max_length=10_000)


class FieldEditPayload(BaseModel):
    field: str = Field(min_length=1, max_length=255)
    old: str = Field(default="", max_length=5000)
    value: str = Field(default="", max_length=5000)


class RecordEditPayload(BaseModel):
    edits: list[FieldEditPayload] = Field(min_length=1, max_length=MAX_ROW_EDITS)
    version: int | None = Field(default=None, ge=1)


class RecordCreatePayload(BaseModel):
    tab: str = Field(min_length=1, max_length=32)
    fields: dict[str, str] = Field(max_length=100)
    # The list API before migration 0165 (the screens until they ask for the base): the base within the family of `tab`
    # — a cable kind of a cable base, «contact» / «lug» of «Терминалы» / «Наконечники». None — the record goes to `tab`.
    cable_kind: CableKind | None = None
    ter_kind: Literal["contact", "lug"] | None = None


class TerKindPayload(BaseModel):
    kind: Literal["contact", "lug"]


class MovePayload(BaseModel):
    tab: TechOperationTab  # another base of the record's sheet family


class WireContactsPayload(BaseModel):
    count: int = Field(default=1, ge=0, le=500)  # 0 — of a cable only the screen comes here, it has a line of its own
    contacts: list[str] = Field(default_factory=list, max_length=500)


class TerminalResolutionPayload(BaseModel):
    article: str = Field(min_length=1, max_length=512)
    wires: list[str] = Field(min_length=1, max_length=200)
    gost_awg: dict[str, int] = Field(default_factory=dict)
    folded: bool = False
    # Who shares a contact at this end, as the card has it (`technology.wires_by_contact`): a line per wire of `wires` — `count` conductors, `contacts` — their numbers;
    # `per` — «двойной обжим», so many wires in every contact; `doubled` — the contacts marked as holding two. Without it every wire is alone in its contact.
    contacts: list[WireContactsPayload] = Field(default_factory=list, max_length=200)
    per: int = Field(default=1, ge=1, le=20)
    doubled: list[str] = Field(default_factory=list, max_length=200)


class SupplymapSnapshotPayload(BaseModel):
    meta: dict[str, Any]
    records: list[dict[str, Any]] = Field(max_length=10_000)
    # БД.ПРОВ / БД.МАТ as sheet tables: {"prov": {"header": [...], "formulaCols": [], "rows": [[...]]}}. The GAS
    # snapshot builder does not emit them; build one from the mirror TSV with `parse_mirror_tsv`.
    tables: dict[str, Any] | None = None


def references_uow_factory(request: Request) -> Callable[[], UnitOfWork]:
    factory = getattr(request.app.state, "references_uow_factory", None)
    if not callable(factory): raise HTTPException(status_code=503, detail="База ERP не настроена")
    return factory


def _run(operation):
    try: return operation()
    except ReferenceValidationError as error: raise Refusal(422, str(error), error.answer) from error
    except MapsChangedError as error: raise Refusal(409, str(error), map_changes_answer(error.changes)) from error
    except IntegrityError as error: raise HTTPException(status_code=409, detail="Справочник изменён конкурентно") from error
    except DBAPIError as error:  # another command holds the record (`hold`): said at once, not a hang nor a 500
        if lock_busy(error): raise HTTPException(status_code=409, detail=BUSY_REASON) from error
        raise


def _maps(entries) -> dict:
    """What «Соответствия» shows (`application.shown_map`: the saved rows and the seeds)."""
    return {name: [{"key": key, "value": value} for key, value in shown_map(kind, entries)] for name, kind in (
        ("suppliers", ReferenceKind.SUPPLIER), ("countries", ReferenceKind.COUNTRY), ("gost_awg", ReferenceKind.GOST_AWG))}


def _map_rights(principal: Principal) -> dict[str, bool]:
    """Who changes which map: supplier/country — the buyer (portalCanWork_ = `procurement` edit). ГОСТ→AWG is not
    saved here any more (owner 10.10.2026): it follows «Сечения AWG ↔ мм²» (`save_gauge`), so a maps save — often from
    a page loaded before a size edit — never writes a stale copy back."""
    return {
        "suppliers": principal.permissions.get("procurement") == "edit",
        "gost_awg": False,
    }


@router.get("/maps")
def maps(principal: Annotated[Principal, Depends(references_maps_view_principal)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)]) -> dict:
    with uow_factory() as uow: entries = uow.references.list()
    return {**_maps(entries), "can_edit": _map_rights(principal)}


@router.put("/maps")
def save_maps(payload: MapsPayload, principal: Annotated[Principal, Depends(references_maps_edit_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)]) -> dict:
    rights = _map_rights(principal)
    kinds = frozenset(
        ({ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY} if rights["suppliers"] else set())
        | ({ReferenceKind.GOST_AWG} if rights["gost_awg"] else set())
    )
    def pairs(rows: list[PairPayload]) -> tuple[ReferencePair, ...]:
        return tuple(ReferencePair(item.key, item.value) for item in rows)

    loaded = None if payload.loaded is None else {
        ReferenceKind.SUPPLIER: pairs(payload.loaded.suppliers), ReferenceKind.COUNTRY: pairs(payload.loaded.countries)}
    entries = _run_edit(lambda: replace_maps(ReplaceMapsCommand(
        suppliers=pairs(payload.suppliers), countries=pairs(payload.countries), gost_awg=pairs(payload.gost_awg),
        actor=principal.actor, now=now, kinds=kinds, loaded=loaded,
    ), uow_factory()))
    return {**_maps(entries), "can_edit": rights}


def _columns(tab: TechOperationTab | None, records: Sequence[TechOperationRecord], own: Sequence[str] = ()) -> list[str]:
    """The tab's columns, the owner's own («+ Столбец») after the sheet's."""
    base = _sheet_columns(tab, records)
    return base + [name for name in own if name not in base]


def _sheet_columns(tab: TechOperationTab | None, records: Sequence[TechOperationRecord]) -> list[str]:
    """Known sheet schema first (so an empty tab still has a create form). ОБ/ОП/ТЕР/КОАКС: the sheet's own columns
    kept by the import, without the schema values derived from them; a snapshot without them shows the schema keys. A
    cable base: its own columns (`CABLE_COLUMNS`)."""
    if tab in EQUIPMENT_TABS:
        return list(CATALOG_COLUMNS[tab.value])
    if tab in CABLE_TABS:
        return list(CABLE_COLUMNS[CABLE_KIND_BY_TAB[tab]])
    if tab in BASE_COLUMNS:
        return list(BASE_COLUMNS[tab])
    if not tab or not records:
        return []
    keys = schema_keys(tab.value)
    richest = max(records, key=lambda item: sum(1 for key in item.fields if key not in keys))
    sheet = [key for key in richest.fields if key not in keys]
    if tab == TechOperationTab.COAX:  # D1–D3 are the cable's («Коаксиальные кабели»), not a connector column; the
        # columns dropped 23.10 and 25.10.2026 (`COAX_DROPPED_COLUMNS`) neither — their values stay in the records
        sheet = [key for key in sheet if not is_coax_cable_column(key) and key not in COAX_DROPPED_COLUMNS]
    if tab in EQUIPMENT_TABS:  # the fields ERP adds to the sheet's columns (code, tool, links)
        sheet += [key for key in EXTRA_KEYS if key not in sheet]
    return sheet or list(richest.fields)


def _archive_json(fact: dict[str, str]) -> dict[str, str]:
    return {"archive_reason": fact["reason"], "archive_by": fact["by"], "archive_at": fact["at"]}


@router.get("/tech-operations")
def tech_operations(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
    tab: TechOperationTab | None = None,
    q: Annotated[str, Query(max_length=255)] = "",
    limit: Annotated[int, Query(ge=1, le=5000)] = 200,
    ter_kind: Literal["contact", "lug"] | None = None,
    family: bool = False,
    include_archived: bool = False,
) -> dict:
    """The rows of one base with its columns. `family` — the rows of every base of the tab's sheet (БД.ТЕР: «Терминалы»
    and «Наконечники»; БД.ПРОВ: the four cable bases) for the readers that look a crimped end or a cable up by its
    article / mark; the columns stay the tab's. «Терминалы» asked whole: every row says its connector series (`group`)
    and the place of that group in the list (`group_order`). `ter_kind` — the list API before migration 0165 («lug» with tab «ter»
    is the base «lug»). БД.ОП: a row of an archived operation («В архив») is left out — the list is what the pickers read —
    unless `include_archived`: then it is in, marked `archived` with its reason."""
    if ter_kind is not None:
        if tab not in TERMINAL_TABS:
            raise HTTPException(status_code=422, detail="Список «Терминалы / Наконечники» бывает только у БД.ТЕР")
        tab = ter_tab(ter_kind)
    with uow_factory() as uow:
        shelved = archived_record_facts(uow) if tab is None or set(tab_family(tab)) & set(ARCHIVABLE_TABS) else {}
        # the archived records are taken out before the limit applies: a short picker search keeps its active matches
        records = uow.tech_operations.list(tab=tab_family(tab) if family and tab is not None else tab, query=q,
                                           limit=limit + len(shelved))
        archived = archived_operation_facts(uow) if tab == TechOperationTab.OPERATION else {}
        if archived and not include_archived:
            records = [item for item in records if archive_key(operation_code(item.fields)) not in archived]
        # A record of a base «В архив» (L15): out of the list the pickers and the screen read, unless `include_archived`;
        # then in, marked, and after every active row — a reader that takes the first match takes the active one.
        archived_count = sum(1 for item in records if item.id in shelved and (not family or item.tab == tab))
        records = ([item for item in records if item.id not in shelved][:limit]
                   + ([item for item in records if item.id in shelved] if include_archived else []))
        metadata = uow.tech_operations.metadata()
        # «Терминалы» as the screen lists them: the connector series of every row, the same whoever asks (REF-W20). The
        # pickers (a query, the family) show no groups and are not kept waiting for them.
        series = {}
        if tab == TechOperationTab.TERMINAL and not family and not q:
            contacts, lugs = (uow.tech_operations.list(tab=base, query="", limit=100_000) for base in TERMINAL_TABS)
            series = terminal_groups([(str(item.id), item.fields, item.id in shelved) for item in contacts],
                                     [item.fields for item in lugs])
        own = custom_columns(tab, uow) if tab is not None else []
        catalog_columns = material_columns(tab, uow) if tab in MATERIAL_CATALOG_TABS else None
        removed = sorted(removed_columns(tab, uow)) if tab in MATERIAL_CATALOG_TABS else []
        if catalog_columns is not None:
            own = [name for name in own if name in catalog_columns]
        # БД.ОБ / БД.ОП: the ids the row is linked by (model, role, tool, «Обслуживает»; the models of the cells)
        extras = uow.equipment.record_extras(records) if hasattr(uow, "equipment") else {}
        catalog = getattr(uow, "instrument_catalog", None)
        if catalog is not None:
            for item in records:
                if item.tab == TechOperationTab.MEASURING:
                    extras.setdefault(item.id, {}).update(catalog.metadata(item.id))
        if getattr(uow, "session", None) is not None:
            for unit_id, passport in instrument_passports(uow.session, [r.id for r in records if r.tab in EQUIPMENT_TABS]).items():
                extras.setdefault(unit_id, {})["instrument_passport"] = passport
    if tab == TechOperationTab.COAX:  # an own column removed from the table 25.10.2026 («Дата цены») is no column
        own = [name for name in own if name not in COAX_DROPPED_COLUMNS]
    if tab in CABLE_TABS:  # nor one removed from a cable base (`CABLE_DROPPED`)
        own = cable_list_own(CABLE_KIND_BY_TAB[tab], own)
    shown = [item for item in records if item.tab == tab] if family else records
    # «Наконечники» (owner 26.10.2026): only the columns lugs fill (`lugs.LUG_COLUMN_SLOTS`), then the owner's own columns
    # of «Наконечники» — every base has its own (owner 28.10.2026: «каждая вкладка в БД — отдельная таблица»).
    columns = ([*lug_columns(_sheet_columns(tab, shown)), *own] if tab == TechOperationTab.LUG
               else catalog_columns if catalog_columns is not None else _columns(tab, shown, own))
    return {
        "metadata": None if metadata is None else {
            **metadata,
            "source_updated_at": metadata["source_updated_at"].isoformat() if metadata["source_updated_at"] else None,
            "imported_at": metadata["imported_at"].isoformat(),
        },
        # Known sheet schema first (so an empty tab still has a create form), else the first row's keys.
        "columns": columns,
        "custom_columns": own,
        **({"removed_columns": removed} if tab in MATERIAL_CATALOG_TABS else {}),
        **({"archived_count": archived_count} if tab in ARCHIVABLE_TABS else {}),
        "records": [{
            "id": str(item.id), "tab": item.tab.value, "display_text": item.display_text,
            "source_sheet": item.source_sheet, **({"cable_kind": item.cable_kind} if item.cable_kind else {}),
            **({"material_group": item.material_group, "classification_status": item.classification_status}
               if item.tab in MATERIAL_TABS else {}),
            # «Терминалы» / «Наконечники»: the kind of the row's base and the one the rule gives (they differ after a
            # move by hand)
            **({"ter_kind": item.ter_kind, "ter_rule": ter_kind_of(item.fields)} if item.ter_kind else {}),
            "fields": normalize_terminal_fields(item.fields) if item.tab in TERMINAL_TABS else item.fields,
            # «Терминалы»: the contact card by protocol v5.2, read from the record as the generator reads it.
            **({"card": terminal_card(item.fields)} if item.tab in TERMINAL_TABS else {}),
            **({"group": series[str(item.id)][0], "group_order": series[str(item.id)][1]} if str(item.id) in series else {}),
            **({"equipment_model_id": str(item.equipment_model_id)} if item.equipment_model_id else {}),
            **({"archived": True, **_archive_json(archived[archive_key(operation_code(item.fields))])}
               if archived and archive_key(operation_code(item.fields)) in archived else {}),
            **({"archived": True, **_archive_json(shelved[item.id])} if item.id in shelved else {}),
            **extras.get(item.id, {}),
        } for item in records],
    }


@router.post("/technology/resolve-terminal")
def resolve_terminal_norm(
    payload: TerminalResolutionPayload,
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        metadata = uow.tech_operations.metadata()
        shelved = archived_record_reasons(uow)
        records = resolvable_records(uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=40_000), shelved)  # contacts, lugs
    if metadata is None or metadata["schema_version"] != TECH_SNAPSHOT_SCHEMA_VERSION:
        raise HTTPException(
            status_code=409,
            detail=f"Загрузите снимок БД.Технология v{TECH_SNAPSHOT_SCHEMA_VERSION}",
        )
    sections = tuple(wire_section(value, payload.gost_awg) for value in payload.wires)
    if payload.folded:
        sections = tuple(fold_wire_section(section) for section in sections)
    if payload.per > 1 or payload.doubled or payload.contacts:
        said = [*payload.contacts, *(WireContactsPayload() for _ in range(len(sections) - len(payload.contacts)))]
        crimped = [CrimpedWire.named(name, section, own.count, own.contacts) for name, section, own in zip(payload.wires, sections, said)]
        sections = tuple(held for held, _places in wires_by_contact(crimped, per=payload.per, doubled=payload.doubled))
    result = resolve_terminal(
        (TerminalRecord.from_fields(record.fields, archived=record.id in shelved) for record in records),
        payload.article,
        sections,
    )
    # `gap` — why the cells of the base give the wires nothing: only then the key, and no number beside it. `note` — the mark of a height that is not the maker's own: it stands beside the number.
    return {
        "applicator": result.applicator,
        "crimp_height": result.crimp_height,
        "pull_force": result.pull_force,
        **({"gap": result.gap} if result.gap else {}),
        "by_section": [
            {
                "section": item.section,
                "crimp_height": item.crimp_height,
                "pull_force": item.pull_force,
                "applicator": item.applicator,
                "range_only": item.range_only,
                "found": item.found,
                **({"gap": item.gap} if item.gap else {}),
                **({"note": item.height_note} if item.height_note else {}),
            }
            for item in result.by_section
        ],
    }


def _not_taken(result: SnapshotReplaceResult) -> dict[str, list[str]]:
    """The terminals a reload left as they were or did not add, by their articles — only when there are any."""
    return {name: list(articles) for name, articles in (("unrefreshed", result.unrefreshed), ("not_added", result.not_added)) if articles}


@router.put("/tech-operations/snapshot")
def save_snapshot(payload: SnapshotPayload, principal: Annotated[Principal, Depends(references_import_principal)], now: Annotated[datetime, Depends(shop_now)], uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)]) -> dict:
    result = _run(lambda: replace_snapshot_report(ReplaceSnapshotCommand(
        schema_version=payload.schema_version, source_updated_at=payload.source_updated_at,
        records=tuple(TechRecordInput(
            tab=item.tab, display_text=item.display_text, search_text=item.search_text,
            source_sheet=item.source_sheet, sort_key=item.sort_key, fields=item.fields,
        ) for item in payload.records), actor=principal.actor, now=now,
    ), uow_factory()))
    return {"records": result.record_count, **_not_taken(result)}


@router.put("/tech-operations/supplymap-snapshot")
def import_supplymap_technology_snapshot(
    payload: SupplymapSnapshotPayload,
    principal: Annotated[Principal, Depends(references_import_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    try:
        snapshot = import_supplymap_snapshot(payload.model_dump())
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    result = _run(lambda: replace_snapshot_report(ReplaceSnapshotCommand(
        schema_version=snapshot.schema_version,
        source_updated_at=snapshot.source_updated_at,
        declared_tabs=tuple(TechOperationTab(tab) for tab in snapshot.declared_tabs),
        records=tuple(TechRecordInput(
            tab=TechOperationTab(item.tab),
            display_text=item.display_text,
            search_text=item.search_text,
            source_sheet=item.source_sheet,
            sort_key=item.sort_key,
            fields=item.fields,
        ) for item in snapshot.records),
        actor=principal.actor,
        now=now,
    ), uow_factory()))
    return {"records": result.record_count, "schema_version": snapshot.schema_version, **_not_taken(result)}


_BASE_LABELS = {
    "op": "БД.ОП — операции", "ob": "БД.ОБ — станки и оборудование", "ter": "БД.ТЕР — терминалы",
    "coax": "БД.КОАКС — коаксиал", "prov": "БД.ПРОВ — провода", "mat": "БД.МАТ — материалы",
    "heat_shrink": "Термоусадка", "cov": "Оболочки",
    "spr_kab": "СПР.КАБ — сечения и диаметры кабеля", "tk_templates": "БД.ТК — шаблоны ТК",
}
# PortalRef.gs REF_BASES_: tile icon and the line under it.
_BASE_TILES = {
    "op": ("⏱", "нормы времени · станки · подготовка"),
    "ob": ("🛠", "инструмент · станки · инв. номера"),
    "ter": ("🔩", "обжим · аппликаторы · зачистка"),
    "coax": ("📡", "разделка D/L · пин и экран"),
    "prov": ("🧵", "марки · сечения · диаметры"),
    "mat": ("🧪", "трубки · оплётки · стяжки"),
    "heat_shrink": ("", "термоусадочные трубки · ТУТ · ТТК"),
    "cov": ("", "оплётки · гофра · кембрик · ленты"),
    "spr_kab": ("📏", "Ø изоляции по AWG · слои коакса"),
    "tk_templates": ("🧩", "шаблоны техкарт · только просмотр"),
}
_BASE_TABS = {
    "op": (TechOperationTab.OPERATION,), "ob": EQUIPMENT_TABS, "ter": TERMINAL_TABS,
    "coax": (TechOperationTab.COAX,), "prov": CABLE_TABS, "mat": (TechOperationTab.MATERIAL,),
    "heat_shrink": (TechOperationTab.HEAT_SHRINK,), "cov": (TechOperationTab.COVERING,),
    "spr_kab": (TechOperationTab.KAB_COAX, TechOperationTab.KAB_AWG),
}


def _record_json(item) -> dict:
    return {"id": str(item.id), "tab": item.tab.value, "display_text": item.display_text,
            "source_sheet": item.source_sheet, "fields": item.fields,
            **({"material_group": item.material_group, "classification_status": item.classification_status}
               if item.tab in MATERIAL_TABS else {}),
            **({"cable_kind": item.cable_kind} if item.cable_kind else {}),
            **({"ter_kind": item.ter_kind, "ter_rule": ter_kind_of(item.fields)} if item.ter_kind else {}),
            **({"equipment_model_id": str(item.equipment_model_id)} if item.equipment_model_id else {})}


def _run_edit(operation):
    try: return _run(operation)
    except StaleRecordError as error: raise Refusal(409, str(error), error.answer) from error
    except LookupError as error: raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/bases")
def bases(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """Portal «Справочник» tiles (portalRefList): each base with its record count; view-only ones marked. БД.ТК
    templates live in «Шаблоны техкарт», so their count is not known here (null)."""
    with uow_factory() as uow:
        counts = uow.tech_operations.counts()
        gauges = len(uow.cable_structure.gauges())
        shelved = set(archived_record_reasons(uow))
        tabs = uow.tech_operations.tabs_of(shelved)
        # «Термоусадка» / «Оболочки» are not in the registry `tabs_of` reads
        others = (uow.tech_operations.get(record_id) for record_id in shelved - set(tabs))
        for record_tab in (*tabs.values(), *(item.tab for item in others if item is not None)):  # an archived record counts in no list
            if counts.get(record_tab):
                counts[record_tab] -= 1
    return {
        "bases": [
            {
                "id": key, "label": label, "editable": key not in VIEW_ONLY_BASES,
                "icon": _BASE_TILES[key][0], "sub": _BASE_TILES[key][1],
                "count": sum(counts.get(tab, 0) for tab in _BASE_TABS[key]) if key in _BASE_TABS else None,
            }
            for key, label in _BASE_LABELS.items()
        ],
        # Tab chips of «База данных»: every base (each its own table: «ter», «lug», «prov», «cab_coax»…), and the cable
        # kinds as «Кабели и провода» shows them (the coax D-table cables without a row included).
        "tabs": {tab.value: counts.get(tab, 0) for tab in TechOperationTab},
        "cables": cable_counts(row for row in list_cables(uow_factory()) if not _shelved_row(row, shelved)),
        "gauges": gauges,
    }


def _dia_json(record) -> dict | None:
    if record is None:
        return None
    return {"id": str(record.id), "cable": record.fields.get("Кабель", record.display_text),
            **{name: record.fields.get(name, "") for name in DIAMETERS}}


def _num(value) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    number = float(value)
    return int(number) if number.is_integer() else number


def _gauge_json(gauge: WireGauge, usage: int = 0) -> dict:
    return {"id": str(gauge.id), "awg": gauge.awg or "", "section_mm2": _num(gauge.section_mm2),
            "conductor_d_mm": _num(gauge.conductor_d_mm), "label": gauge.label, "wires": usage}


def _hookup_json(wire: HookupWire | None) -> dict | None:
    if wire is None:
        return None
    return {"id": str(wire.id), "series": wire.series, "gauge_id": str(wire.gauge_id), "insulation": wire.insulation,
            "outer_d_mm": _num(wire.outer_d_mm), "voltage_v": wire.voltage_v, "temp_min_c": wire.temp_min_c,
            "temp_max_c": wire.temp_max_c, "conductor_material": wire.conductor_material,
            "insulation_thickness_mm": _num(wire.insulation_thickness_mm)}


def _card_json(card: CoaxCard | None) -> dict | None:
    if card is None:
        return None
    return {
        "id": str(card.id), "name": card.name, "family": card.family,
        "layers": [{"layer": item.layer, "label": LAYER_LABELS[item.layer], "material": item.material,
                    "diameter_mm": _num(item.diameter_mm)} for item in card.layers],
        "connectors": [{"family": item.family, "max_ghz": _num(item.max_ghz), "max_note": item.max_note,
                        "span_to_ghz": _num(item.span_to_ghz)} for item in card.connectors],
        "markers": [{"freq_mhz": _num(item.freq_mhz), "peak": item.freq_mhz is None, "vswr_max": _num(item.vswr_max),
                     "vswr_ref": _num(item.vswr_ref), "note": item.note} for item in card.markers],
        "attenuation": [{"freq_mhz": _num(item.freq_mhz), "kind": item.kind, "value": _num(item.value), "unit": item.unit,
                         "ref_length_m": _num(item.ref_length_m), "temp_c": _num(item.temp_c),
                         "loss_db_m": _num(item.loss_db_m), "derived": item.derived, "interpolated": item.interpolated,
                         "source": item.source, "basis": item.basis} for item in card.attenuation],
        "span_from_mhz": _num(card.span_from_mhz), "span_to_ghz": _num(card.span_to_ghz), "span_note": card.span_note,
        "fc_ghz": _num(card.fc_ghz), "fc_note": card.fc_note, "max_operating_ghz": _num(card.max_operating_ghz),
        "max_operating_note": card.max_operating_note, "notes": card.notes, "sources": list(card.sources),
        "confidence": card.confidence, "verified": card.verified, "changes": list(card.changes),
        "params": {key: _num(value) for key, value in card.params.items()}, "param_notes": dict(card.param_notes),
        "full_name": card.full_name,
        "aliases": [{"alias": item.alias, "kind": item.kind, "supplier": item.supplier, "url": item.url}
                    for item in card.aliases],
        "maker": card.maker, "article": card.article, "base_type": card.base_type,
        "min_operating_mhz": _num(card.min_operating_mhz),
        "documents": [{"title": item.title, "url": item.url, "kind": item.kind} for item in card.documents],
    }


def _connector_cells(record) -> dict:
    """The cells «Совместимые разъёмы» shows of a БД.КОАКС row; of «Источник данных» — only its first part, the site
    the supplier is named by (the rest is the research log: 1.4 MB over the list, 26.10.2026)."""
    cells = {name: record.fields[name] for name in CONNECTOR_FIELDS if record.fields.get(name)}
    if "Источник данных" in cells:
        cells["Источник данных"] = cells["Источник данных"].split(",")[0].strip()
    return cells


def _cable_json(row: CableRow, catalog: CableCatalog | None = None, cells: dict[str, dict] | None = None) -> dict:
    """A row of «Кабели и провода». With `cells` (the list), a coax row names its connectors by id (`connector_ids`) and
    each connector's cells go once into `cells` — 127 coax rows share 881 connectors 4 475 times (26.10.2026: 5.5 of the
    list's 11 MB); without it (one row) the connectors come with the row (`connectors`)."""
    result = {
        "id": str(row.record.id) if row.record else f"dia:{row.dia.id}" if row.dia else f"card:{row.card.id}",
        "kind": row.kind.value, "auto_kind": row.auto.value, "reason": row.reason, "manual": row.manual,
        "cable": row.cable, "record": _record_json(row.record) if row.record else None,
        "dia": _dia_json(row.dia), "dia_hint": _dia_json(row.dia_hint),
        "card": _card_json(row.card), "card_exact": row.card_exact,
    }
    if catalog is not None and row.kind == CableKind.COAX:
        connectors, family = compatible_connectors(row, catalog.connectors)
        if cells is None:
            result["connectors"] = [{"id": str(record.id), "fields": _connector_cells(record)} for record in connectors]
        else:
            result["connector_ids"] = [str(record.id) for record in connectors]
            for record in connectors:
                if str(record.id) not in cells:
                    cells[str(record.id)] = _connector_cells(record)
        result["connectors_family"] = family
    if catalog is not None and row.kind == CableKind.WIRE:
        wire = catalog.hookups.get(row.key)
        result["hookup"] = _hookup_json(wire)
        if wire is None:  # not structured yet: what the БД.ПРОВ row says, and why it was not parsed
            parsed = parse_hookup(row.cable, row.record.fields if row.record else {}, catalog.gauges)
            result["hookup_problem"] = parsed.problem or ("нет серии" if not parsed.series else "")
            result["hookup_suggestion"] = {
                "series": parsed.series, "gauge_id": str(parsed.gauge.id) if parsed.gauge else "",
                "insulation": parsed.insulation, "outer_d_mm": _num(parsed.outer_d_mm), "voltage_v": parsed.voltage_v,
                "temp_min_c": parsed.temp_min_c, "temp_max_c": parsed.temp_max_c,
                "conductor_material": "", "insulation_thickness_mm": None,
            }
    return result


def _shelved_row(row: CableRow, shelved) -> bool:
    return row.record is not None and row.record.id in shelved


@router.get("/cables")
def cables(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
    include_archived: bool = False,
) -> dict:
    """«Кабели и провода»: БД.ПРОВ rows in the list each stores — коаксиальные / монтажные / многожильные; each list has
    its own columns (`columns_by_kind`: the list's, then the owner's of it; `custom_columns_by_kind` — the owner's;
    `removed_columns_by_kind` — removed 25.10.2026: no column, only the row's card shows and edits them).
    `columns` / `custom_columns` — of all lists together. A coax cable is joined with the D1·D2·D3 row the generator uses for its name and
    its card and the БД.КОАКС connectors made for it (`cables.compatible_connectors`); D-table cables and cards without
    a БД.ПРОВ row are coax rows of their own. A монтажный wire carries its
    structure (series, size row, …) or, not structured yet, what its БД.ПРОВ row suggests. `gauges` — «Сечения AWG ↔
    мм²» with the number of wires on each size. `connector_cells` — every coax row's connectors once (id → cells),
    the rows name theirs in `connector_ids`."""
    catalog = cable_catalog(uow_factory())
    with uow_factory() as uow:
        shelved = archived_record_facts(uow)
    # «В архив» (L15): an archived cable leaves the lists unless `include_archived` (then marked, after the active rows);
    # an archived connector leaves «Совместимые разъёмы».
    catalog = replace(catalog, connectors={key: [item for item in items if item.id not in shelved]
                                           for key, items in catalog.connectors.items()})
    active = [row for row in catalog.rows if not _shelved_row(row, shelved)]
    archived_rows = [row for row in catalog.rows if _shelved_row(row, shelved)]
    cells: dict[str, dict] = {}
    rows = [_cable_json(row, catalog, cells) for row in active]
    if include_archived:
        rows += [{**_cable_json(row, catalog, cells), "archived": True, **_archive_json(shelved[row.record.id])}
                 for row in archived_rows]
    return {"columns": list(BASE_COLUMNS[TechOperationTab.WIRE]) + catalog.columns, "custom_columns": catalog.columns,
            "columns_by_kind": catalog.columns_by_kind, "custom_columns_by_kind": catalog.custom_by_kind,
            "removed_columns_by_kind": catalog.removed_by_kind,
            "counts": cable_counts(active),
            "archived_counts": cable_counts(archived_rows),
            "rows": rows,
            "connector_cells": cells,
            "gauges": [_gauge_json(gauge, catalog.usage.get(gauge.id, 0)) for gauge in catalog.gauges]}


class GaugePayload(BaseModel):
    awg: str = Field(default="", max_length=8)
    section_mm2: str = Field(min_length=1, max_length=32)
    conductor_d_mm: str = Field(default="", max_length=32)  # an old client's «strands» is ignored (column dropped, 0114)


def _save_gauge(gauge_id: UUID | None, payload: GaugePayload, principal: Principal, now: datetime, uow_factory) -> dict:
    gauge = _run_edit(lambda: save_gauge(SaveGaugeCommand(
        gauge_id=gauge_id, awg=payload.awg, section_mm2=payload.section_mm2, conductor_d_mm=payload.conductor_d_mm,
        actor=principal.actor, now=now,
    ), uow_factory()))
    return _gauge_json(gauge)


@router.post("/wire-gauges", status_code=201)
def create_wire_gauge(
    payload: GaugePayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _save_gauge(None, payload, principal, now, uow_factory)


@router.put("/wire-gauges/{gauge_id}")
def update_wire_gauge(
    gauge_id: UUID,
    payload: GaugePayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _save_gauge(gauge_id, payload, principal, now, uow_factory)


# A token never deletes (owner 12.10.2026): `refs:write` loads and edits rows, removing one stays with a person.
@router.delete("/wire-gauges/{gauge_id}", status_code=204, dependencies=[Depends(refuse_api_tokens("Токен API не удаляет строки справочника."))])
def remove_wire_gauge(
    gauge_id: UUID,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> None:
    _run_edit(lambda: delete_gauge(gauge_id, principal.actor, now, uow_factory()))


class HookupValues(BaseModel):
    series: str = Field(default="", max_length=255)
    gauge_id: UUID
    insulation: str = Field(default="", max_length=512)
    outer_d_mm: str = Field(default="", max_length=32)
    voltage_v: str = Field(default="", max_length=32)
    temp_min_c: str = Field(default="", max_length=32)
    temp_max_c: str = Field(default="", max_length=32)


class HookupPayload(HookupValues):
    # What the screen showed (null — the wire was not structured yet); a different current value → 409.
    old: HookupValues | None = None
    # Not sent — the stored value stays (the screen does not edit them yet; the file import fills them).
    conductor_material: str | None = Field(default=None, max_length=255)
    insulation_thickness_mm: str | None = Field(default=None, max_length=32)


def _old_hookup(record_id: UUID, old: HookupValues | None, uow_factory) -> HookupWire | None:
    if old is None:
        return None
    with uow_factory() as uow:
        record = uow.tech_operations.get(record_id)
    mark = str(record.fields.get("Марка") or record.display_text) if record else "?"
    try:
        return HookupWire.create(mark=mark, series=old.series, gauge_id=old.gauge_id, insulation=old.insulation,
                                 outer_d_mm=old.outer_d_mm, voltage_v=old.voltage_v, temp_min_c=old.temp_min_c,
                                 temp_max_c=old.temp_max_c)
    except ReferenceValidationError as error:
        raise HTTPException(status_code=409, detail="Провод уже поменяли — откройте его заново") from error


class NewDiametersPayload(BaseModel):
    dia_id: UUID | None = None  # the D-table row the cable's name already has
    old: dict[str, str] = Field(default_factory=dict, max_length=3)
    value: dict[str, str] = Field(max_length=3)


class NewRecordPayload(RecordCreatePayload):
    # REFA-04: what the cable forms save along with a new record, in the same transaction — nothing is left behind
    # when any part is refused. `hookup` — a монтажный wire's structure (`old`: the mark's structure the screen
    # showed, a new colour of a structured mark); `diameters` — D1–D3 of a coax cable named by its «Марка».
    hookup: HookupPayload | None = None
    diameters: NewDiametersPayload | None = None


class RecordSavePayload(RecordEditPayload):
    # REFA-04: a cable form's save of an existing row in one transaction — the cells, D1–D3 (`old`/`dia_id` — of the
    # cable's name before the edit), the mark's structure, then the move to `tab`. Without them — a plain cell edit.
    edits: list[FieldEditPayload] = Field(default_factory=list, max_length=MAX_ROW_EDITS)
    hookup: HookupPayload | None = None
    diameters: NewDiametersPayload | None = None
    tab: TechOperationTab | None = None


EXISTING_PARTS_REFUSED = ("D1–D3 имеющейся строки, строение марки и перенос в другую базу меняет только тот, кому "
                          "«Справочник» открыт на правку")


def _new_hookup(hookup: HookupPayload | None, mark: str) -> NewHookup | None:
    if hookup is None:
        return None
    old = None
    if hookup.old is not None:
        try:
            old = HookupWire.create(mark=mark or "?", series=hookup.old.series,
                                    gauge_id=hookup.old.gauge_id, insulation=hookup.old.insulation,
                                    outer_d_mm=hookup.old.outer_d_mm, voltage_v=hookup.old.voltage_v,
                                    temp_min_c=hookup.old.temp_min_c, temp_max_c=hookup.old.temp_max_c)
        except ReferenceValidationError as error:
            raise HTTPException(status_code=409, detail="Провод уже поменяли — откройте его заново") from error
    return NewHookup(series=hookup.series, gauge_id=hookup.gauge_id, insulation=hookup.insulation,
                     outer_d_mm=hookup.outer_d_mm, voltage_v=hookup.voltage_v, temp_min_c=hookup.temp_min_c,
                     temp_max_c=hookup.temp_max_c, old=old, conductor_material=hookup.conductor_material,
                     insulation_thickness_mm=hookup.insulation_thickness_mm)


def _rewrites_shared(hookup: HookupPayload | None, diameters: NewDiametersPayload | None) -> bool:
    """Whether a new record's save also changes what already exists: the D row its name already has, or the structure
    of a mark that has other colours. An add-only person («erprefadd») gives the new record's own values only."""
    if diameters is not None and diameters.dia_id is not None:
        return True
    if hookup is None or hookup.old is None:
        return False
    values = HookupValues.model_fields
    return (any(getattr(hookup, name) != getattr(hookup.old, name) for name in values)
            or hookup.conductor_material is not None or hookup.insulation_thickness_mm is not None)


@router.put("/cables/{record_id}/hookup")
def save_hookup_wire(
    record_id: UUID,
    payload: HookupPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Монтажные провода»: the structure of a БД.ПРОВ wire; its БД.ПРОВ cells are written in step."""
    old = _old_hookup(record_id, payload.old, uow_factory)
    wire, record = _run_edit(lambda: save_hookup(SaveHookupCommand(
        record_id=record_id, series=payload.series, gauge_id=payload.gauge_id, insulation=payload.insulation,
        outer_d_mm=payload.outer_d_mm, voltage_v=payload.voltage_v, temp_min_c=payload.temp_min_c,
        temp_max_c=payload.temp_max_c, old=old, actor=principal.actor, now=now,
        conductor_material=payload.conductor_material, insulation_thickness_mm=payload.insulation_thickness_mm,
    ), uow_factory()))
    return {"hookup": _hookup_json(wire), "record": _record_json(record)}


@router.post("/coax-cards/import")
def import_coax(
    principal: Annotated[Principal, Depends(references_import_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """Reloads the coax cards, then their full names and aliases, from the committed files (`load_cables`), as the
    server does on every update."""
    from .load_cables import ARTICLES_FILE, read_seed

    try:
        document, articles = read_seed(), read_seed(ARTICLES_FILE)
    except (OSError, ValueError) as error:
        raise HTTPException(status_code=422, detail=f"Файл карточек не прочитан: {error}") from error
    cards = _run(lambda: import_coax_cards(document, principal.actor, now, uow_factory()))
    return {**cards, "names": _run(lambda: import_coax_names(articles, principal.actor, now, uow_factory()))}


@router.get("/coax-cards")
def coax_cards(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Кабель по изготовителю» генератора ЭТК (владелец 01.12.2026): every coax cable card, short — its name (the
    choice `coax.cableCard` stores), maker and article (none at a type card), the type card it falls back to, the rated
    span and the names it is known by (the BOM's cable and a kit's supplier link find the card by them)."""
    with uow_factory() as uow:
        cards = uow.cable_structure.cards()
    return {"cards": [{
        "name": card.name, "maker": card.maker, "article": card.article, "type": type_card(card, cards).name,
        "full_name": card.full_name, "min_operating_mhz": _num(card.min_operating_mhz),
        "max_operating_ghz": _num(card.max_operating_ghz),
        "aliases": [item.alias for item in card.aliases],
        "urls": sorted({item.url for item in card.aliases if item.url}),
    } for card in cards]}


@router.get("/coax-dia")
def coax_dia(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """СПР.КАБ · коаксиал as the ETK generator reads it: the D1·D2·D3 rows, then one row per other name of a cable
    (full name, supplier article, another spelling of the mark) with that cable's D1–D3 (`coax_dia_rows`)."""
    with uow_factory() as uow:
        rows = coax_dia_rows(uow)
    return {"metadata": None, "columns": ["Кабель", *DIAMETERS], "records": [
        {"id": "", "tab": TechOperationTab.KAB_COAX.value, "display_text": str(row.get("Кабель") or ""),
         "source_sheet": "", "fields": row} for row in rows]}


class CableKindPayload(BaseModel):
    kind: CableKind


@router.put("/cables/{record_id}/kind")
def move_cable(
    record_id: UUID,
    payload: CableKindPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """The list API before migration 0165: a cable moved to the base of `kind` (`PUT …/tech-operations/{id}/tab`)."""
    with uow_factory() as uow:
        found = uow.tech_operations.get(record_id)
    if found is None or found.tab not in CABLE_TABS:
        raise HTTPException(status_code=404, detail="Кабель не найден в БД.ПРОВ")
    record = _run_edit(lambda: move_record(MoveRecordCommand(record_id, cable_tab(payload.kind), principal.actor, now),
                                           uow_factory()))
    with uow_factory() as uow:
        diameters = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10_000)
    [row] = [item for item in cable_rows([record], diameters) if item.record is not None]
    return _cable_json(row)


class DiametersPayload(BaseModel):
    cable: str = Field(min_length=1, max_length=512)
    dia_id: UUID | None = None
    old: dict[str, str] = Field(default_factory=dict, max_length=3)
    value: dict[str, str] = Field(max_length=3)


@router.put("/cables/diameters")
def save_cable_diameters(
    payload: DiametersPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    record = _run_edit(lambda: set_coax_diameters(SetCoaxDiametersCommand(
        cable=payload.cable, dia_id=payload.dia_id, old=payload.old, value=payload.value, actor=principal.actor, now=now,
    ), uow_factory()))
    return _dia_json(record)


@router.get("/coverings")
def coverings(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
    tab: Literal["heat_shrink", "cov"] = "cov",
    include_archived: bool = False,
) -> dict:
    """One physical material catalog, parsed for its stored groups and ordered by size. The archived records are left out
    (`archived_count` says how many) unless `include_archived`: then they follow the others, marked with the reason."""
    return coverings_catalog(uow_factory(), TechOperationTab(tab), include_archived=include_archived)


class CoveringGroupPayload(BaseModel):
    group: str = Field(default="", max_length=32)


@router.put("/coverings/{record_id}/group")
def put_covering_group(
    record_id: UUID,
    payload: CoveringGroupPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    record = _run_edit(lambda: set_covering_group(SetCoveringGroupCommand(
        record_id=record_id, group=payload.group, actor=principal.actor, now=now), uow_factory()))
    return _record_json(record)


def _new_diameters(diameters: NewDiametersPayload | None) -> NewDiameters | None:
    return None if diameters is None else NewDiameters(value=diameters.value, dia_id=diameters.dia_id, old=diameters.old)


@router.patch("/tech-operations/{record_id}")
def edit_tech_record(
    record_id: UUID,
    payload: RecordSavePayload,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    with uow_factory() as uow:
        current = uow.tech_operations.get(record_id)
    edits = [(item.field, item.value) for item in payload.edits]
    refuse_renames(principal, current, edits)
    refuse_moves(principal, current, edits)
    parts = payload.hookup is not None or payload.diameters is not None or payload.tab is not None
    if parts and not may_rename(principal):
        raise HTTPException(status_code=403, detail=EXISTING_PARTS_REFUSED)
    mark = str((current.fields.get("Марка") or current.display_text) if current is not None else "")
    record = _run_edit(lambda: edit_record(EditRecordCommand(
        record_id=record_id,
        edits=tuple(FieldEdit(item.field, item.old, item.value) for item in payload.edits),
        actor=principal.actor, now=now, version=payload.version,
        hookup=_new_hookup(payload.hookup, mark), diameters=_new_diameters(payload.diameters), move_to=payload.tab,
    ), uow_factory()))
    return {**_record_json(record), **_mark_change(current, record, uow_factory)}


def _mark_change(before: TechOperationRecord | None, record: TechOperationRecord, uow_factory) -> dict:
    """`mark_change` of a coax cable that got another mark: the D row it has now (it went along with the mark) and the
    connectors that still name the old one. No such change — no key."""
    if before is None or record.tab != TechOperationTab.CAB_COAX or cable_key(cable_mark(before)) == cable_key(cable_mark(record)):
        return {}
    with uow_factory() as uow:
        rows = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=100_000)
        named = connectors_of_mark(cable_mark(before), uow)
    return {"mark_change": {
        "old": cable_mark(before), "new": cable_mark(record),
        "dia": _dia_json(diameter_index(rows).get(cable_key(cable_mark(record)))),
        "connectors": [{"id": str(record_id), "article": article, "wire": wire} for record_id, article, wire in named]}}


class ColumnPayload(BaseModel):
    tab: TechOperationTab
    name: str = Field(min_length=1, max_length=200)  # the limit proper (60) is the use case's, with its own words
    cable_kind: CableKind | None = None  # БД.ПРОВ: the cable list whose column it is (required there)
    ter_kind: Literal["contact", "lug"] | None = None  # БД.ТЕР: «Терминалы» (default) or «Наконечники»


@router.post("/tech-operations/columns", status_code=201, dependencies=[Depends(refuse_api_tokens("Токен API не меняет состав столбцов."))])
def add_tech_column(
    payload: ColumnPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«+ Столбец»: an empty column of the owner's own in every record of the table (the cable bases, БД.МАТ, БД.КОАКС,
    «Терминалы», «Наконечники», БД.ОП). `cable_kind` / `ter_kind` — the list API before migration 0165."""
    tab = _run(lambda: family_member(payload.tab, payload.cable_kind, payload.ter_kind))
    records = _run_edit(lambda: add_column(ColumnCommand(
        tab=tab, name=payload.name, actor=principal.actor, now=now), uow_factory()))
    return {"tab": tab.value, "name": " ".join(payload.name.split()), "records": records,
            "cable_kind": CABLE_KIND_BY_TAB.get(tab)}


@router.post("/tech-operations/columns/remove", dependencies=[Depends(refuse_api_tokens("Токен API не меняет состав столбцов."))])
def remove_tech_column(
    payload: ColumnPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """Removes the owner's own column; its values go to the journal."""
    tab = _run(lambda: family_member(payload.tab, payload.cable_kind, payload.ter_kind))
    records = _run_edit(lambda: remove_column(ColumnCommand(
        tab=tab, name=payload.name, actor=principal.actor, now=now), uow_factory()))
    return {"tab": tab.value, "name": payload.name, "records": records, "cable_kind": CABLE_KIND_BY_TAB.get(tab)}


class ViewColumnPayload(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    visible: bool


class ColumnViewPayload(BaseModel):
    columns: list[ViewColumnPayload] = Field(max_length=300)  # empty — drop the shared set


@router.get("/column-views")
def get_column_views(
    principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """The shared column set of every table that has one (owner 22.10.2026) and whether the caller may change it."""
    with uow_factory() as uow:
        views = column_views(uow)
    return {"views": views, "can_edit": principal.permissions.get("erpref") == "edit"}


@router.put("/column-views/{view}", dependencies=[Depends(refuse_api_tokens("Токен API не меняет столбцы таблиц."))])
def put_column_view(
    view: str,
    payload: ColumnViewPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Сохранить для всех»: which columns of a table are shown to everyone, and in what order."""
    columns = _run(lambda: save_column_view(SaveColumnViewCommand(
        view=view, columns=tuple(ViewColumn(item.key, item.visible) for item in payload.columns),
        actor=principal.actor, now=now), uow_factory()))
    return {"view": view, "columns": columns}


@router.post("/tech-operations", status_code=201)
def create_tech_record(
    payload: NewRecordPayload,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    if payload.tab in VIEW_ONLY_BASES:
        raise HTTPException(status_code=422, detail="База только для просмотра")
    try: tab = TechOperationTab(payload.tab)
    except ValueError as error: raise HTTPException(status_code=422, detail="Неизвестная база") from error
    tab = _run(lambda: family_member(tab, payload.cable_kind, payload.ter_kind))
    if _rewrites_shared(payload.hookup, payload.diameters) and not may_rename(principal):
        raise HTTPException(status_code=403, detail=EXISTING_PARTS_REFUSED)
    hookup = _new_hookup(payload.hookup, str(payload.fields.get("Марка") or ""))
    diameters = _new_diameters(payload.diameters)
    record = _run_edit(lambda: create_record(CreateRecordCommand(
        tab=tab, fields=payload.fields, actor=principal.actor, now=now, hookup=hookup, diameters=diameters,
    ), uow_factory()))
    return _record_json(record)


@router.put("/tech-operations/{record_id}/tab")
def move_tech_record(
    record_id: UUID,
    payload: MovePayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Перенести в другую базу»: a row moved by hand to another base of its sheet family — «Терминалы» ↔
    «Наконечники», or between the cable bases (`application.move_record`). Its id stays."""
    record = _run_edit(lambda: move_record(MoveRecordCommand(record_id, payload.tab, principal.actor, now), uow_factory()))
    return _record_json(record)


@router.put("/tech-operations/{record_id}/ter-kind")
def move_terminal(
    record_id: UUID,
    payload: TerKindPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """The list API before migration 0165: «Терминалы» ↔ «Наконечники» (`PUT …/tech-operations/{id}/tab`)."""
    with uow_factory() as uow:
        found = uow.tech_operations.get(record_id)
    if found is not None and found.tab not in TERMINAL_TABS:
        raise HTTPException(status_code=422, detail="Список «Терминалы / Наконечники» бывает только у строки БД.ТЕР")
    record = _run_edit(lambda: move_record(MoveRecordCommand(record_id, ter_tab(payload.kind), principal.actor, now),
                                           uow_factory()))
    return _record_json(record)


# --- «Склад → база данных»: a stock article tied to / made into a record, and the journal of it (T14) ---

class StockLinkPayload(BaseModel):
    """`record_id` + no `edits` — tie the lot to the record; `record_id` + `edits` — change the record from the lot;
    no `record_id` — a new record in `tab` from `fields`."""
    lot_id: UUID
    record_id: UUID | None = None
    tab: str | None = Field(default=None, max_length=32)
    fields: dict[str, str] = Field(default_factory=dict, max_length=100)
    edits: list[FieldEditPayload] = Field(default_factory=list, max_length=MAX_ROW_EDITS)


def _stock_link_json(entry: StockLinkEntry) -> dict:
    article = entry.article
    return {
        "id": str(entry.id), "occurred_at": entry.occurred_at.isoformat(), "event": entry.event.value,
        "lot_id": str(article.lot_id), "warehouse": article.warehouse, "grn": article.grn, "package": article.package,
        "article": article.article, "name": article.name,
        "record_id": None if entry.record_id is None else str(entry.record_id), "record_tab": entry.record_tab.value,
        "record_text": entry.record_text,
        "changes": [{"field": change.field, "old": change.old, "new": change.new} for change in entry.changes],
        "actor_name": entry.actor_name,
    }


def _tab_of(value: str | None) -> TechOperationTab | None:
    if value is None or value == "":
        return None
    if value in VIEW_ONLY_BASES:
        raise HTTPException(status_code=422, detail="База только для просмотра")
    try: return TechOperationTab(value)
    except ValueError as error: raise HTTPException(status_code=422, detail="Неизвестная база") from error


@router.post("/stock-links")
def link_stock(
    payload: StockLinkPayload,
    request: Request,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    tab = _tab_of(payload.tab)
    warehouse = getattr(request.app.state, "warehouse_uow_factory", None)
    if not callable(warehouse):
        raise HTTPException(status_code=503, detail="Склад ERP не настроен")
    article = read_stock_article(warehouse, payload.lot_id)
    if article is None:
        raise HTTPException(status_code=404, detail="Партия склада не найдена")
    if payload.record_id is not None and payload.edits:
        with uow_factory() as uow:
            current = uow.tech_operations.get(payload.record_id)
        edits = [(item.field, item.value) for item in payload.edits]
        refuse_renames(principal, current, edits)
        refuse_moves(principal, current, edits)
    result = _run_edit(lambda: link_stock_article(LinkStockCommand(
        article=article, actor=principal.actor, now=now, record_id=payload.record_id, tab=tab,
        fields=payload.fields, edits=tuple(FieldEdit(item.field, item.old, item.value) for item in payload.edits),
    ), uow_factory()))
    return {"record": _record_json(result.record),
            "entry": None if result.entry is None else _stock_link_json(result.entry)}


@router.get("/stock-links")
def stock_link_journal(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
    record_id: Annotated[UUID | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> dict:
    return {"entries": [_stock_link_json(entry) for entry in stock_links(uow_factory(), record_id=record_id, limit=limit)]}


# --- БД.ОБ: numbering, «Ещё такой же», «что обжимает» ---

class TargetPayload(BaseModel):
    kind: str = Field(min_length=1, max_length=32)
    key: str = Field(min_length=1, max_length=255)
    label: str = Field(default="", max_length=255)


@router.get("/tech-operations/equipment-number")
def equipment_number(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
    type: Annotated[str, Query(max_length=255)] = "",
) -> dict:
    """The number a new record of this type gets if «Инв. номер» is left empty, and its row number."""
    with uow_factory() as uow:
        rows = [item.fields for item in uow.tech_operations.list(tab=EQUIPMENT_TABS, query="", limit=10_000)]
    return {"inventory": next_model_inventory(type.strip(), rows), "row": next_row_number(rows)}


@router.post("/tech-operations/{record_id}/duplicate", status_code=201)
def duplicate_tech_record(
    record_id: UUID,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _record_json(_run_edit(lambda: duplicate_equipment(record_id, principal.actor, now, uow_factory())))


@router.delete("/equipment/{record_id}", dependencies=[Depends(refuse_api_tokens("Токен API не удаляет оборудование."))])
def delete_equipment_record(
    record_id: UUID,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    from .application import delete_equipment
    try:
        record = _run_edit(lambda: delete_equipment(record_id, principal.actor, now, uow_factory()))
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail="Экземпляр связан с заданиями, рецептами или ресурсами") from error
    return {"id": str(record.id)}


@router.delete("/tech-operations/{record_id}", dependencies=[Depends(refuse_api_tokens("Токен API не удаляет строки справочника."))])
def delete_material_record(
    record_id: UUID,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    from .application import delete_record
    try:
        record = _run_edit(lambda: delete_record(record_id, principal.actor, now, uow_factory(), catalog_only=True))
    except IntegrityError as error:
        raise HTTPException(status_code=409, detail="Запись связана с другими документами") from error
    return {"id": str(record.id)}


# «В архив» / «Вернуть из архива» of a mistaken record and «Где используется» before it (owner 21.12.2026 via L15):
# «Справочник» on edit; «добавлять» (`erprefadd`) does not; no scope is named — an API token never passes.
references_archive_principal = require_section(
    "erpref", "edit", detail="Переносить записи в архив и возвращать их может только редактор справочника.",
)


class BroughtCell(BaseModel):
    field: str = Field(max_length=255)
    old: str = Field(default="", max_length=20_000)
    new: str = Field(default="", max_length=20_000)


class RecordArchiveBody(BaseModel):
    reason: str = Field(default="", max_length=1_000)  # required; its limit is checked with a Russian message inside
    # «Вернуть из архива»: the cells the window showed as brought up to date (`/return-plan`); any other plan — 409
    brought: list[BroughtCell] | None = Field(default=None, max_length=500)


def _archive_record(record_id: UUID, body: RecordArchiveBody, principal: Principal, now: datetime, uow_factory,
                    archive: bool) -> dict:
    command = RecordArchiveCommand(
        record_id=record_id, reason=body.reason, actor=principal.actor, now=now, archive=archive,
        brought=None if body.brought is None else tuple((cell.field, cell.old, cell.new) for cell in body.brought))
    try:
        return _run_edit(lambda: set_record_archived(command, uow_factory()))
    except RecordArchiveConflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/tech-operations/{record_id}/archive")
def archive_record(
    record_id: UUID,
    body: RecordArchiveBody,
    principal: Annotated[Principal, Depends(references_archive_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«В архив»: the record leaves the lists and pickers; nothing is deleted, whatever names it keeps resolving it. The
    reason is required. 409 — it is already archived."""
    return _archive_record(record_id, body, principal, now, uow_factory, True)


@router.post("/tech-operations/{record_id}/unarchive")
def unarchive_record(
    record_id: UUID,
    body: RecordArchiveBody,
    principal: Annotated[Principal, Depends(references_archive_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Вернуть из архива» (the reason is required). 409 — it is not in the archive any more."""
    return _archive_record(record_id, body, principal, now, uow_factory, False)


@router.get("/tech-operations/{record_id}/usage")
def record_usage(
    record_id: UUID,
    _principal: Annotated[Principal, Depends(references_archive_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Где используется» — information for the «В архив» window, never a gate: the first places by name, how many in
    all, and whether the search finished (`complete`; a search over ~2 s or a failure says so — archiving is safe
    either way). Read-only, no lock. Asked apart from `/reissue`, so it never waits on it."""
    from app.workflows.reference_usage import record_usage as find_usage
    return _run_edit(lambda: find_usage(record_id, uow_factory))


@router.get("/tech-operations/{record_id}/return-plan")
def record_return_plan(
    record_id: UUID,
    _principal: Annotated[Principal, Depends(references_archive_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """The cells «Вернуть из архива» brings up to date from an active row of the same mark / article (field, old, new):
    the window shows them and sends them back, `/unarchive` writes exactly these. Quick — it reads one base and never
    waits for the check of the issued ETKs (`/reissue`). An active record brings nothing. `refused` — only when the server
    would refuse the return, or «В архив» of an active record, whatever the reason typed: the window says it at once;
    with it `existing` — the other row, to open it."""
    with uow_factory() as uow:
        open_tables(uow)
        record = uow.tech_operations.get(record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Запись справочника не найдена")
        archived = set(archived_record_reasons(uow))
        plan = bring_up_to_date_plan(record, uow, archived - {record_id}) if record_id in archived else ()
        refused, other = part_switch(record, record_id not in archived, uow)
        existing = {} if other is None else {"existing": existing_record(other, uow).as_dict()}
    return {"brought": [{"field": edit.field, "old": edit.old, "new": edit.value} for edit in plan], **({"refused": refused, **existing} if refused else {})}


@router.get("/tech-operations/{record_id}/reissue")
def record_reissue(
    record_id: UUID,
    request: Request,
    _principal: Annotated[Principal, Depends(references_archive_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """What «В архив» / «Вернуть из архива» changes in the issued ETKs, said before the action: the cards that get a new
    revision (`cards`; `checked` of `total` evaluated within the time budget, `more` not), the active twin they move to
    and whether revisions are automatic (`auto`) — `etk_refresh.reissue_preview`; `touches` False — nothing a card reads
    changes, no card had to be checked; `failed` — the ETKs could not be read."""
    from app.workflows.etk_refresh import reissue_preview
    techcards = getattr(request.app.state, "techcards_uow_factory", None)
    return _run_edit(lambda: reissue_preview(record_id, uow_factory, techcards if callable(techcards) else None))


@router.get("/tech-operations/crimp-codes")
def crimp_code_list(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: crimp_codes(uow_factory()))


@router.get("/tech-operations/crimp-targets")
def crimp_target_list(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: crimp_targets(uow_factory()))


@router.get("/tech-operations/{record_id}/crimps")
def crimp_list(
    record_id: UUID,
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: crimp_overview(record_id, uow_factory()))


@router.post("/tech-operations/{record_id}/crimps/terminals/{terminal_id}")
def crimp_add_terminal(
    record_id: UUID, terminal_id: UUID,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: change_terminal(record_id, terminal_id, add=True, actor=principal.actor, now=now, uow=uow_factory()))


@router.delete("/tech-operations/{record_id}/crimps/terminals/{terminal_id}",
               dependencies=[Depends(refuse_api_tokens("Токен API не снимает связи инструмента с контактами."))])
def crimp_remove_terminal(
    record_id: UUID, terminal_id: UUID,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: change_terminal(record_id, terminal_id, add=False, actor=principal.actor, now=now, uow=uow_factory()))


@router.post("/tech-operations/{record_id}/crimps/targets")
def crimp_add_target(
    record_id: UUID, payload: TargetPayload,
    principal: Annotated[Principal, Depends(references_add_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    items = _run_edit(lambda: change_target(record_id, payload.model_dump(), add=True, actor=principal.actor, now=now, uow=uow_factory()))
    return {"targets": items}


@router.post("/tech-operations/{record_id}/crimps/targets/remove")
def crimp_remove_target(
    record_id: UUID, payload: TargetPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    items = _run_edit(lambda: change_target(record_id, payload.model_dump(), add=False, actor=principal.actor, now=now, uow=uow_factory()))
    return {"targets": items}


# --- Equipment identity (owner 05.11.2026: «связка должна быть не через название, а через идентификатор») ---

class ServesPayload(BaseModel):
    unit_ids: list[UUID] = Field(default_factory=list, max_length=500)


class RolePayload(BaseModel):
    role: Literal["operational", "supporting"]


class UnitModelPayload(BaseModel):
    model_id: UUID | None = None  # None — a model of its own


@router.get("/equipment-models")
def equipment_model_list(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """БД.ОБ as models: id, name / article / maker, role («operational» — does operations, «supporting» — serves
    machines, never the machine of an operation), «Группа на экране» (`screen_group`, a code of `screen_groups` or
    null), its units and how many operations link to it; `screen_groups` — [{code, label}] in the screen's order."""
    return {"models": equipment_models(uow_factory()), "screen_groups": equipment_screen_groups()}


@router.get("/equipment-links/report")
def equipment_link_report(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """What is not linked by id and why (read-only): БД.ОП cells, «Для инструмента», card templates, models."""
    return equipment_links_report(uow_factory())


@router.put("/equipment-models/{model_id}/role", dependencies=[Depends(refuse_api_tokens("Токен API не подтверждает роль оборудования."))])
def equipment_model_role(
    model_id: UUID, payload: RolePayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: set_equipment_role(model_id, payload.role, principal.actor, now, uow_factory()))


# «Группа на экране» (owner 21.11.2026, migration 0216): the group of «Производство → Оборудование» the model's machines
# stand in; null — «авто» (the keyword rule). Journaled; answers the model as GET /equipment-models lists it. The code is
# checked by the repository against `domain.SCREEN_GROUPS` (a Russian 422), not here.
class ScreenGroupPayload(BaseModel):
    group: str | None


@router.put("/equipment-models/{model_id}/screen-group",
            dependencies=[Depends(refuse_api_tokens("Токен API не меняет группу оборудования на экране."))])
def equipment_model_screen_group(
    model_id: UUID, payload: ScreenGroupPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return _run_edit(lambda: set_equipment_screen_group(model_id, payload.group, principal.actor, now, uow_factory()))


@router.put("/tech-operations/{record_id}/serves")
def equipment_serves(
    record_id: UUID, payload: ServesPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    """«Обслуживает» of a supporting unit: the whole list of units it serves."""
    return {"serves_unit_ids": _run_edit(lambda: set_equipment_serves(
        record_id, payload.unit_ids, principal.actor, now, uow_factory()))}


@router.put("/tech-operations/{record_id}/equipment-model")
def equipment_unit_model(
    record_id: UUID, payload: UnitModelPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return {"equipment_model_id": _run_edit(lambda: set_equipment_model(
        record_id, payload.model_id, principal.actor, now, uow_factory()))}


# «Показывать в «Оборудовании»» (owner 19.11.2026, migration 0206): the checkbox of a БД.ОБ machine that puts it on the
# screen «Производство → Оборудование». Machines of the tab «Оборудование» only; every change is journaled.
class ShownPayload(BaseModel):
    shown: bool


@router.get("/equipment-shown")
def equipment_shown(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return {"ids": equipment_shown_ids(uow_factory())}


@router.put("/equipment/{record_id}/shown")
def equipment_shown_set(
    record_id: UUID,
    payload: ShownPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return {"id": str(record_id), "shown": _run_edit(lambda: set_equipment_shown(
        record_id, payload.shown, principal.actor, now, uow_factory()))}


# «Кто налаживает» (owner 20.11.2026, migration 0213): «Сам оператор» (the default for every machine) or «Наладчик».
# Machines of the tab «Оборудование» only; every change is journaled. Nothing waits for setup because of it.
class SetupByPayload(BaseModel):
    setup_by: Literal["operator", "technician"]


@router.get("/equipment-setup-by")
def equipment_setup_by(
    _principal: Annotated[Principal, Depends(references_view_principal)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return {"technician_ids": equipment_technician_ids(uow_factory())}


@router.put("/equipment/{record_id}/setup-by")
def equipment_setup_by_set(
    record_id: UUID,
    payload: SetupByPayload,
    principal: Annotated[Principal, Depends(references_edit_principal)],
    now: Annotated[datetime, Depends(shop_now)],
    uow_factory: Annotated[Callable[[], UnitOfWork], Depends(references_uow_factory)],
) -> dict:
    return {"id": str(record_id), "setup_by": _run_edit(lambda: set_equipment_setup_by(
        record_id, payload.setup_by, principal.actor, now, uow_factory()))}
