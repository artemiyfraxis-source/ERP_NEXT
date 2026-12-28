"""Transactional replacement of reference maps and technology snapshots."""

from __future__ import annotations
from .equipment_catalogs import CATALOG_COLUMNS, CATALOG_TYPES, equipment_tab
from .domain import EQUIPMENT_TABS, MATERIAL_TABS, MATERIAL_CATALOG_TABS, archive_aggregate, archive_key, archived_operations
from .domain import ARCHIVABLE_TABS, archived_records
from .material_catalogs import DERIVED_COLUMN_TITLES, column_identity, prepare as prepare_material

import contextlib
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field as dc_field, replace
from datetime import datetime
from typing import Callable, Iterable, Iterator, Mapping, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.bulk_import import AUDIT_KEYS_MAX
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .cable_structure import (
    MARK_FIELD, MIRRORED_FIELDS, CoaxCard, CoaxNames, HookupWire, WireGauge, alias_dia_rows, cards_from_seed,
    gauge_gost_awg, hookup_from_parse, names_from_articles, parse_hookup, refreshed_hookup, section_key,
    validate_aliases, validate_gauges, vocabulary_cells, vocabulary_changes, written_back_fields,
)
from .cables import (
    DIAMETERS, CableKind, CableRow, dia_cable, auto_kind, cable_mark, cable_rows, clean_diameter, connectors_by_cable, diameter_index,
    NOT_HOOKUP_REASON, hookup_series, lan_fill, resolve_kind,
)
from .domain import (
    CABLE_COLUMNS, CABLE_DROPPED, CABLE_KIND_BY_TAB, CABLE_KIND_VALUES, CABLE_TABS, CABLE_WRITABLE, COAX_DROPPED_COLUMNS,
    SCREEN_GROUPS, TERMINAL_TABS, TERMINAL_TITLES, cable_fields, cable_list_own, cable_tab, custom_column_prefix, family_root, tab_family,
    ter_tab,
)
from .domain import NO_MARK_REASON, WIRE_COLOR_FIELD, WIRE_ROW_OWN, check_wire_color, split_colors, wire_color_rows, wire_color_words, wire_identity, wire_taken_words
from .domain import BASE_COLUMNS, CUSTOM_COLUMN_TABS, EDITABLE_TABS, MAX_COLUMN_NAME, cable_key, MAP_KINDS, MAX_ROW_EDITS, SHEET_TABLE_TABS, _clean_cell, normalized_cable_key, pair_is_blank, ReferenceEntry, ReferenceKind, ReferenceValidationError, SnapshotSkips, StaleRecordError, TechOperationRecord, TechOperationTab, validate_entries
from .domain import StockArticle, StockLinkChange, StockLinkEntry, StockLinkEvent
from .domain import checked_values, shown_title
from .domain import (
    SUPPLIER_BY_LINK, CableMarkInUseError, ExistingRecord, ExistingRecordError, MapChange, RecordInUseError, StaleMapsError, article_twin_key,
    cable_twin_key, half_filled_problem, merge_country_pairs, wire_twin_key,
)
from .lugs import ter_kind_of
from .core_colors import CORE_COLORS_FIELD, CORES_FIELD as CORES_COUNT_FIELD, core_colors_problem
from .equipment import (
    BASE_KEY, CODE_KEY, EXTRA_KEYS, INV_KEY, NAME_KEYS, ROW_KEY, base_value as fields_base, field, next_instance_inventory,
    prepare_equipment, normalize_equipment_fields, sync_name_edits, updated_display,
)
from .technology import (
    COAX_CABLE_DIAMETERS_REASON, TECH_SNAPSHOT_SCHEMA_VERSION, is_coax_cable_column, checked_numbers, normalize_terminal_fields,
    operation_grade_problem, part_cells, row_article, schema_columns,
    schema_display_text, schema_keys, stored_schema_keys, sync_schema_fields, terminal_card_problems, terminal_field_twins, terminal_parts,
)


class ReferenceRepository(Protocol):
    def list(self) -> Sequence[ReferenceEntry]: ...
    def replace(self, entries: tuple[ReferenceEntry, ...]) -> None: ...
    def add(self, entry: ReferenceEntry) -> None: ...
    def discard(self, kind: ReferenceKind, normalized_key: str) -> bool: ...


class TechOperationRepository(Protocol):
    def list(self, *, tab: TechOperationTab | Sequence[TechOperationTab] | None, query: str, limit: int) -> Sequence[TechOperationRecord]: ...
    def counts(self) -> dict[TechOperationTab, int]: ...
    def get(self, record_id: UUID) -> TechOperationRecord | None: ...
    def save(self, record: TechOperationRecord) -> None: ...
    def delete(self, record_id: UUID) -> None: ...
    def deleted_mirror_records(self, records: tuple[TechOperationRecord, ...]) -> tuple[TechOperationRecord, ...]: ...
    def lock_identity(self, scope: str, key: str) -> None: ...  # held until the transaction ends (REFA-01)
    def lock_identities(self, scope: str, keys: Sequence[str]) -> None: ...  # the same, several keys in their order
    def part_twins(self, record: TechOperationRecord, *, live: bool) -> dict[UUID, set[str]]: ...  # the other rows, live or archived, of the terminal's parts → the keys shared
    def replace(self, records: tuple[TechOperationRecord, ...], *, schema_version: int, source_updated_at: datetime | None, imported_at: datetime, keep_tabs: tuple[TechOperationTab, ...] = (), preserve_erp_edits: bool = False, keep_mirror_keys: frozenset[tuple[TechOperationTab, str]] = frozenset(), deleted: tuple[TechOperationRecord, ...] = (), sheet_rows: Mapping[UUID, int] = {}) -> SnapshotSkips: ...
    def metadata(self) -> dict | None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class CableStructureRepository(Protocol):
    def gauges(self) -> list[WireGauge]: ...
    def save_gauge(self, gauge: WireGauge) -> None: ...
    def delete_gauge(self, gauge_id: UUID) -> None: ...
    def gauge_usage(self) -> dict[UUID, int]: ...
    def hookups(self) -> list[HookupWire]: ...
    def hookup(self, mark_key: str) -> HookupWire | None: ...
    def save_hookup(self, wire: HookupWire, now: datetime) -> None: ...
    def cards(self) -> list[CoaxCard]: ...
    def replace_cards(self, cards: Sequence[CoaxCard], now: datetime) -> dict[str, int]: ...
    def replace_names(self, names: dict[str, CoaxNames]) -> dict[str, int]: ...


class StockLinkRepository(Protocol):
    """«Склад → база данных» journal: append-only — rows are added and read, never changed."""
    def add(self, entry: StockLinkEntry) -> None: ...
    def list(self, *, record_id: UUID | None = None, lot_id: UUID | None = None, limit: int = 500) -> list[StockLinkEntry]: ...


class OperationTemplateCodes(Protocol):
    """Port (app/workflows/new_operation.py): the codes of the operation card templates (БД.ТК), read in the same
    transaction as the БД.ОП write. A unit of work without it (`operation_templates` absent) skips the template check."""
    def codes(self) -> set[str]: ...


class CableMarkPlaces(Protocol):
    """Port (app/workflows/cable_mark_places.py): the ETKs, kit sets and drafts that name a coax cable by its mark, read in
    the transaction of the rename. A unit of work without it renames no cable that has D1–D3."""
    def places(self, mark: str) -> list[str]: ...


class UnitOfWork(Protocol):
    references: ReferenceRepository
    tech_operations: TechOperationRepository
    cable_structure: CableStructureRepository
    audit: AppendOnlyRepository
    stock_links: StockLinkRepository
    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class ReferencePair:
    key: str
    value: str


@dataclass(frozen=True)
class ReplaceMapsCommand:
    suppliers: tuple[ReferencePair, ...]
    countries: tuple[ReferencePair, ...]
    gost_awg: tuple[ReferencePair, ...]
    actor: Actor
    now: datetime
    # The maps this actor may change (None = all). The others keep what is stored: supplier and country maps are the
    # buyer's (portalCanWork_), ГОСТ→AWG belongs to «Справочник» (erpref).
    kinds: frozenset[ReferenceKind] | None = None
    # The rows the client loaded, as it was given them (`shown_map`); None — a client that does not say (a page open
    # since before this release): what is stored and not among its rows stays, nobody knows whether it saw it.
    loaded: Mapping[ReferenceKind, tuple[ReferencePair, ...]] | None = None


@dataclass(frozen=True)
class TechRecordInput:
    tab: TechOperationTab
    display_text: str
    search_text: str
    source_sheet: str
    sort_key: str
    fields: dict[str, str]
    sheet_row: int = 0  # the row of the sheet; 0 — not known


@dataclass(frozen=True)
class ReplaceSnapshotCommand:
    schema_version: int
    source_updated_at: datetime | None
    records: tuple[TechRecordInput, ...]
    actor: Actor
    now: datetime
    declared_tabs: tuple[TechOperationTab, ...] = ()
    keep_other_tabs: bool = False  # partial load (mirror ПРОВ/МАТ): every tab not in the payload stays as it is
    preserve_erp_edits: bool = False  # mirror reload: records edited/created in ERP are neither overwritten nor deleted


def mirror_keys(records) -> list[str]:
    """Identity of each mirror row: hash of (tab, display, sort_key) plus the occurrence number among equal ones,
    so twin rows get distinct stable keys. The key is stored on the record and does not change when it is edited."""
    seen: Counter = Counter()
    keys = []
    for item in records:
        base = f"{item.tab.value}\x1f{item.display_text.strip()}\x1f{str(item.sort_key or item.display_text).strip()}"
        keys.append(hashlib.sha1(f"{base}\x1f{seen[base]}".encode("utf-8")).hexdigest())
        seen[base] += 1
    return keys


def _audit(event_type: str, actor: Actor, now: datetime, details: dict, uow: UnitOfWork) -> None:
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=UUID("00000000-0000-0000-0000-000000000010"),
        event_type=event_type, actor=actor, occurred_at=now, details=details,
    ))


def shown_map(kind: ReferenceKind, entries: Iterable[ReferenceEntry]) -> list[tuple[str, str]]:
    """What «Соответствия» shows of a map: suppliers — the saved rows, the SUPPLIER_BY_LINK seed while neither map was
    ever saved (stored on the first save); countries — the saved rows and the seed for the keys not saved (owner
    12.10.2026); sizes — the saved rows."""
    entries = list(entries)
    saved = [(entry.key, entry.value) for entry in entries if entry.kind == kind]
    if kind == ReferenceKind.SUPPLIER and not any(
            entry.kind in (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY) for entry in entries):
        return list(SUPPLIER_BY_LINK)
    return merge_country_pairs(saved) if kind == ReferenceKind.COUNTRY else saved


def map_changes(kind: ReferenceKind, loaded: Iterable[ReferencePair], entries: Iterable[ReferenceEntry]) -> list[MapChange]:
    """The rows of a map that are not what the client loaded, in the order stored, then those gone. The place of a row
    is no change."""
    def by_key(pairs: Iterable[tuple[str, str]]) -> dict[str, tuple[str, str]]:
        found = {}
        for key, value in pairs:
            with contextlib.suppress(ReferenceValidationError):
                found[ReferenceEntry.create(kind, key, value, 0).normalized_key] = (key.strip(), value.strip())
        return found

    was, now = by_key((pair.key, pair.value) for pair in loaded), by_key(shown_map(kind, entries))
    return [*(MapChange(kind.value, key, was[name][1] if name in was else None, value)
              for name, (key, value) in now.items() if was.get(name) != (key, value)),
            *(MapChange(kind.value, key, value, None) for name, (key, value) in was.items() if name not in now)]


def replace_maps(command: ReplaceMapsCommand, uow: UnitOfWork) -> tuple[ReferenceEntry, ...]:
    """«Соответствия»: the whole set of the maps in `kinds`. The rows stored must be the ones the client loaded
    (`command.loaded`) — else 409 with the rows changed since, nothing written; the writes themselves are compared again
    under a row lock (`ReferenceRepository.replace`), so two saves at once never lose a row. A half-filled row is refused
    by name, a wholly empty one is no row; the same set as stored writes nothing."""
    kinds = frozenset(MAP_KINDS) if command.kinds is None else command.kinds
    given = {
        ReferenceKind.SUPPLIER: command.suppliers,
        ReferenceKind.COUNTRY: command.countries,
        ReferenceKind.GOST_AWG: command.gost_awg,
    }
    if halves := [problem for kind in MAP_KINDS if kind in kinds for pair in given[kind]
                  if (problem := half_filled_problem(kind, pair.key, pair.value))]:
        raise ReferenceValidationError("; ".join(halves) + ". Заполните или уберите строку — ничего не записано")
    fresh = tuple(
        ReferenceEntry.create(kind, pair.key, pair.value, position)
        for kind in (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY, ReferenceKind.GOST_AWG) if kind in kinds
        for position, pair in enumerate(pair for pair in given[kind] if not pair_is_blank(pair.key, pair.value))
    )
    with uow:
        stored = tuple(uow.references.list())
        if command.loaded is not None:
            if changes := [change for kind in MAP_KINDS if kind in kinds and kind in command.loaded
                           for change in map_changes(kind, command.loaded[kind], stored)]:
                raise StaleMapsError(changes)
            unknown: tuple[ReferenceEntry, ...] = ()
        else:
            named = {(entry.kind, entry.normalized_key) for entry in fresh}
            rows = Counter(entry.kind for entry in fresh)
            unknown = tuple(replace(entry, position=rows[entry.kind] + entry.position) for entry in stored
                            if entry.kind in kinds and (entry.kind, entry.normalized_key) not in named)
        entries = tuple(entry for entry in stored if entry.kind not in kinds) + fresh + unknown
        validate_entries(entries)
        if _as_shown(entries) == _as_shown(stored):
            return stored
        uow.references.replace(entries)
        entries = tuple(uow.references.list())  # with what somebody added meanwhile: the client is given what is stored
        _audit("references.maps_replaced", command.actor, command.now, {
            name: sum(1 for entry in entries if entry.kind is kind)
            for name, kind in (
                ("suppliers", ReferenceKind.SUPPLIER), ("countries", ReferenceKind.COUNTRY),
                ("gost_awg", ReferenceKind.GOST_AWG),
            )
        }, uow)
        uow.commit()
    return entries


def _as_shown(entries: Iterable[ReferenceEntry]) -> list[tuple[str, str, str]]:
    """The rows of the entries in their order, without the ids and the numbers of their places."""
    return [(entry.kind.value, entry.key, entry.value)
            for entry in sorted(entries, key=lambda entry: (entry.kind.value, entry.position))]


def replace_snapshot(command: ReplaceSnapshotCommand, uow: UnitOfWork) -> int:
    return replace_snapshot_detailed(command, uow)[0]


def replace_snapshot_detailed(command: ReplaceSnapshotCommand, uow: UnitOfWork) -> tuple[int, dict[str, int]]:
    """(records written, {tab: mirror records skipped because they were edited in ERP})."""
    result = replace_snapshot_report(command, uow)
    return result.record_count, result.skipped_edited


@dataclass(frozen=True)
class SnapshotReplaceResult:
    record_count: int
    skipped_edited: dict[str, int]
    skipped_deleted: tuple[TechOperationRecord, ...]
    unrefreshed: tuple[str, ...] = ()  # `SnapshotSkips`: terminals the reload left as they were, terminals of the sheet the base has not got → why
    not_added: dict[str, str] = dc_field(default_factory=dict)


def replace_snapshot_report(command: ReplaceSnapshotCommand, uow: UnitOfWork, *, dry_run: bool = False) -> SnapshotReplaceResult:
    """Build and match the same snapshot for a preview or a transactional replacement."""
    if command.schema_version != TECH_SNAPSHOT_SCHEMA_VERSION:
        raise ReferenceValidationError(
            f"Ожидается схема БД.Технология v{TECH_SNAPSHOT_SCHEMA_VERSION}"
        )
    keyed = list(zip(command.records, mirror_keys(command.records)))
    # БД.ПРОВ / БД.МАТ are replaced only when the snapshot carries them (rows or an explicit table); a sheet is replaced
    # with every base of its family (БД.ТЕР — «Терминалы» and «Наконечники», БД.ПРОВ — the four cable bases).
    given = {*(item.tab for item in command.records), *command.declared_tabs}
    present = {tab for sheet in given for tab in tab_family(sheet)}
    keep_tabs = tuple(tab for tab in (tuple(TechOperationTab) if command.keep_other_tabs else SHEET_TABLE_TABS) if tab not in present)
    with uow:
        # A БД.ТЕР sheet row goes to «Наконечники» or «Терминалы» by the rule (`lugs.ter_kind_of`).
        built = {index: TechOperationRecord.create(
            tab=item.tab, display_text=item.display_text, search_text=item.search_text,
            source_sheet=item.source_sheet, sort_key=item.sort_key,
            fields=normalize_equipment_fields(item.fields) if item.tab in EQUIPMENT_TABS else item.fields, mirror_key=key,
            ter_kind=ter_kind_of(item.fields) if item.tab == TechOperationTab.TERMINAL else None,
        ) for index, (item, key) in enumerate(keyed) if item.tab not in CABLE_TABS}
        # A БД.ПРОВ sheet row takes its cable base by the rule over the D-table this load leaves (`resolve_kind`, the
        # moves by mark included) and the columns of that base; a row given in a cable base stays there.
        diameters = [record for record in built.values() if record.tab == TechOperationTab.KAB_COAX] \
            if TechOperationTab.KAB_COAX in present else None
        kind_of = _kind_rule(uow, diameters)
        for index, (item, key) in enumerate(keyed):
            if item.tab in CABLE_TABS:
                kind = kind_of(item.fields, str(item.fields.get(MARK_FIELD) or item.display_text).strip()) \
                    if item.tab == TechOperationTab.WIRE else CableKind(CABLE_KIND_BY_TAB[item.tab])
                # a монтажный wire: one row per colour of the sheet's «Цвета» (owner 20.10.2026), one mirror key
                variants = wire_color_rows(item.fields) if kind == CableKind.WIRE else [item.fields]
                built[index] = tuple(TechOperationRecord.create(
                    tab=item.tab, display_text=item.display_text, search_text=item.search_text,
                    source_sheet=item.source_sheet, sort_key=item.sort_key, fields=_wire_fields(kind, fields, uow),
                    mirror_key=key, cable_kind=kind.value,
                ) for fields in variants)
        sheet_rows = {record.id: item.sheet_row for index, (item, _key) in enumerate(keyed) if item.sheet_row and isinstance(built[index], tuple)
                      for record in built[index]}
        records = tuple(record for index in range(len(keyed))
                        for record in (built[index] if isinstance(built[index], tuple) else (built[index],)))
        deleted = uow.tech_operations.deleted_mirror_records(records) if command.preserve_erp_edits else ()
        deleted_ids = {record.id for record in deleted}
        records = tuple(record for record in records if record.id not in deleted_ids)
        if dry_run:
            return SnapshotReplaceResult(len(records), {}, deleted)
        skipped = uow.tech_operations.replace(
            records, keep_tabs=keep_tabs, schema_version=command.schema_version,
            source_updated_at=command.source_updated_at, imported_at=command.now,
            preserve_erp_edits=command.preserve_erp_edits,
            keep_mirror_keys=frozenset((family_root(record.tab), record.mirror_key) for record in deleted if record.mirror_key),
            deleted=deleted, sheet_rows=sheet_rows,
        ) or SnapshotSkips({})
        details = {"schema_version": command.schema_version, "records": len(records)}
        if command.preserve_erp_edits:
            details["skipped_edited_in_erp"] = sum(skipped.edited.values())
            details["skipped_deleted_in_erp"] = len(deleted)
        for name, articles in (("terminals_unrefreshed", skipped.unrefreshed), ("terminals_not_added", skipped.not_added)):
            if articles:
                more = len(articles) - AUDIT_KEYS_MAX
                details[name] = [*list(articles)[:AUDIT_KEYS_MAX], *([f"… и ещё {more}"] if more > 0 else [])]
        _audit("references.tech_snapshot_replaced", command.actor, command.now, details, uow)
        uow.commit()
    return SnapshotReplaceResult(len(records), skipped.edited, deleted, skipped.unrefreshed, skipped.not_added)


@dataclass(frozen=True)
class FieldEdit:
    field: str
    old: str
    value: str


@dataclass(frozen=True)
class EditRecordCommand:
    record_id: UUID
    edits: tuple[FieldEdit, ...]
    actor: Actor
    now: datetime
    version: int | None = None
    # REFA-04: what a cable form saves with the row, in the same transaction (`edit_record`)
    hookup: "NewHookup | None" = None  # «Монтажные провода»: the mark's structure
    diameters: "NewDiameters | None" = None  # «Коаксиальные кабели»: D1–D3 of the cable's name before the edit
    move_to: TechOperationTab | None = None  # «перенести в другую базу» of the family, after the edit


@dataclass(frozen=True)
class NewHookup:
    """The structure of the монтажный wire being created (REFA-04), as `SaveHookupCommand` takes it."""
    series: str
    gauge_id: UUID
    insulation: str = ""
    outer_d_mm: str = ""
    voltage_v: str = ""
    temp_min_c: str = ""
    temp_max_c: str = ""
    old: HookupWire | None = None  # the mark's structure the screen showed (a new colour of a structured mark)
    conductor_material: str | None = None
    insulation_thickness_mm: str | None = None


@dataclass(frozen=True)
class NewDiameters:
    """D1–D3 of the coax cable being created (REFA-04), as `SetCoaxDiametersCommand` takes them; `dia_id` / `old` — the
    D-table row the cable's name already has (None / empty — none)."""
    value: dict[str, str]
    dia_id: UUID | None = None
    old: dict[str, str] = dc_field(default_factory=dict)


@dataclass(frozen=True)
class CreateRecordCommand:
    tab: TechOperationTab
    fields: dict[str, str]
    actor: Actor
    now: datetime
    # Compatibility of the list API (before migration 0165): the base within the family of `tab` — a cable kind / a
    # БД.ТЕР kind («contact» / «lug»). None — the record goes to `tab` itself.
    cable_kind: CableKind | None = None
    ter_kind: str | None = None
    hookup: NewHookup | None = None  # «Монтажные провода»: written with the record (REFA-04)
    diameters: NewDiameters | None = None  # «Коаксиальные кабели»: written with the record (REFA-04)


def _search_text(record: TechOperationRecord) -> str:
    return " ".join(f"{record.display_text} {' '.join(record.fields.values())}".casefold().split())


def _check_terminal_card(tab: TechOperationTab, fields: dict[str, str]) -> None:
    """БД.ТЕР: a card the database CHECKs would refuse (gender, insulation Ø, datasheet) is refused here in words."""
    if tab in TERMINAL_TABS and (problems := terminal_card_problems(fields)):
        raise ReferenceValidationError("; ".join(problems))


def _check_terminal_identity(tab: TechOperationTab, fields: dict[str, str]) -> None:
    """БД.ТЕР «Терминалы», new row: a contact with no series and no article cannot be found or ordered — refused with
    the fields named (a row with only maker + AWG was saved blank and could not be deleted)."""
    if tab != TechOperationTab.TERMINAL:
        return
    missing = []
    if not str(fields.get("terSeries") or "").strip():
        missing.append("«Серия»")
    if not (str(fields.get("terArticle") or "").strip() or str(fields.get("terArticleBag") or "").strip()):
        missing.append("«Артикул контакта (катушка)» или «Артикул контакта (пакет)»")
    if missing:
        raise ReferenceValidationError("Терминал без " + " и ".join(missing) + ": заполните — иначе запись не найти и не заказать")


def _check_numbers(tab: TechOperationTab, before: Mapping[str, str], after: Mapping[str, str]) -> dict[str, str]:
    """REFA-05 / REFB-02: the numbers the ETK generator and planning read (`technology.checked_numbers`) — a changed
    one is empty or a number of its field's kind («abc», «-5», «два» refused, the field named); returns `after` with
    the changed numbers stored the sheets' way, with a decimal comma («2.5» → «2,5»)."""
    fields, problems = checked_numbers(tab.value, before, after)
    # REF-01 / REF-15: crimp heights, forces, current, impedance, frequency, yes/no cells
    fields, more = checked_values(tab, before, fields, terminal_field_twins(fields) if tab in TERMINAL_TABS else None)
    if problems or more:
        raise ReferenceValidationError("; ".join([*problems, *more]))
    return fields


def _check_core_colors(cable_kind: str | None, fields: Mapping[str, str], edited: set[str] | None = None) -> None:
    """«Цвета жил» of a многожильный cable (10.12.2026): every item a colour the ETK generator can draw, as many as
    «Число жил» — refused in words naming the bad item (`core_colors.core_colors_problem`). Checked on a new row and on an
    edit of either field; the other lists have no such column."""
    if cable_kind != CableKind.MULTI.value or (edited is not None and not edited & {CORE_COLORS_FIELD, CORES_COUNT_FIELD}):
        return
    if problem := core_colors_problem(dict(fields)):
        raise ReferenceValidationError(problem)


MATERIAL_GROUP_FIELD = "Группа"
MATERIAL_GROUP_REASON = "Группа: выберите группу расходника — без неё запись не видна во вкладке «Расходники»"


def _check_material_group(tab: TechOperationTab, fields: Mapping[str, str], edited: set[str] | None = None) -> None:
    """REFA-03: a «Расходники» row lists under its «Группа»; a row written without one would vanish from the tab. Checked
    on «+ Запись» and on an edit of «Группа»; a record made from a stock lot keeps its own flow (the warehouse screen)."""
    if (tab == TechOperationTab.MATERIAL and (edited is None or MATERIAL_GROUP_FIELD in edited)
            and not str(fields.get(MATERIAL_GROUP_FIELD) or "").strip()):
        raise ReferenceValidationError(MATERIAL_GROUP_REASON)


def _fold(value: object) -> str:
    return "".join(str(value or "").casefold().split())


def _identities(tab: TechOperationTab, fields: Mapping[str, str]) -> list[tuple[str, str]]:
    """REFA-01: what a record is known by in its base — (key, words for the refusal); a record matching another on ANY
    key is a duplicate; none — nothing to compare. A контакт / наконечник — its article; a БД.КОАКС row — article ×
    cable (one row per cable of a connector); a cable of a non-монтажный base — its mark (a монтажный wire: mark ×
    colour, `_check_wire_row`); a material — its name × maker, and its article × maker when it has one: a name carries
    no maker («ТУТ 4/2 черная»), the same tube of КВТ and of Raychem are two rows (an empty maker equals an empty one)."""
    if tab in TERMINAL_TABS:
        article = str(fields.get("terArticle") or "").strip()
        return [(_fold(article), f"Запись с артикулом «{article}»")] if article else []
    if tab == TechOperationTab.COAX:
        article = str(fields.get("coaxArticle") or fields.get("Артикул") or "").strip()
        wire = str(fields.get("coaxWire") or fields.get("Провод") or "").strip()
        words = f"Разъём с артикулом «{article}»" + (f" под кабель «{wire}»" if wire else "")
        return [(f"{_fold(article)}|{cable_key(wire)}", words)] if article else []
    if tab in CABLE_TABS and tab != TechOperationTab.WIRE:
        mark = str(fields.get(MARK_FIELD) or "").strip()
        return [(cable_key(mark), f"Кабель «{mark}»")] if cable_key(mark) else []
    if tab in MATERIAL_TABS:
        name, article, maker = (str(fields.get(key) or "").strip() for key in ("Наименование", "Артикул", "Производитель"))
        of_maker = f" производителя «{maker}»" if maker else " без производителя"
        keys = [(f"name|{_fold(name)}|{_fold(maker)}", f"Материал «{name}»{of_maker}")] if name else []
        if article:
            keys.append((f"article|{_fold(article)}|{_fold(maker)}", f"Материал с артикулом «{article}»{of_maker}"))
        return keys
    return []


def _twin_identities(tab: TechOperationTab, fields: Mapping[str, str]) -> list[tuple[str, str]]:
    """`_identities` to refuse a second row by (REF-W07): a cable's mark and a coax connector's article × cable folded
    («2×0,5» = «2x0.5», «SMA-female» = «SMA female»). Never to resolve a text (`_resolution_keys`): two rows stored
    before this stay two rows for the ETK build, each found as it was."""
    if tab == TechOperationTab.COAX:
        article = str(fields.get("coaxArticle") or fields.get("Артикул") or "").strip()
        wire = str(fields.get("coaxWire") or fields.get("Провод") or "").strip()
        return [(f"{article_twin_key(article)}|{cable_twin_key(wire)}", words) for _key, words in _identities(tab, fields)]
    if tab in CABLE_TABS:
        return [(cable_twin_key(fields.get(MARK_FIELD)), words) for _key, words in _identities(tab, fields)]
    return _identities(tab, fields)


def existing_record(record: TechOperationRecord, uow) -> ExistingRecord:
    """The row that is there, as a refusal names and opens it."""
    article = (cable_mark(record) if record.tab in CABLE_TABS else row_article(record.fields) if record.tab in TERMINAL_TABS
               else operation_code(record.fields) if record.tab == TechOperationTab.OPERATION
               else record.fields.get("coaxArticle") or record.fields.get("Артикул") if record.tab == TechOperationTab.COAX
               else record.fields.get("Наименование"))
    return ExistingRecord(record.id, record.tab.value, str(article or record.display_text).strip(),
                          record.id in archived_record_reasons(uow))


def _lock_identity(uow: UnitOfWork, tab: TechOperationTab, key: str) -> None:
    """Serializes the writers of one record identity of a base family until the transaction ends (the store's lock):
    a double or concurrent submit waits, then reads the first one's row and is refused."""
    if key:
        uow.tech_operations.lock_identity(family_root(tab).value, key)


def _part_locks(tab: TechOperationTab, fields: Mapping[str, str]) -> set[str]:
    """The locks of a terminal's part (`technology.terminal_parts`): of two writers of one part by two signs the second one sees the row of the first and is
    refused in words, not by the index."""
    return {f"part|{key}" for key in terminal_parts(fields)} if tab in TERMINAL_TABS else set()


def _check_unique(tab: TechOperationTab, fields: Mapping[str, str], uow: UnitOfWork,
                  self_id: UUID | None = None, before: Mapping[str, str] | None = None) -> None:
    """REFA-01: no second record of the same identity (`_identities`) in the base family — a double submit or a retry
    after a refusal gives one record. Read under the transaction of the write, after `_lock_identity`. A terminal that is
    there (`self_id`) may take the article only an archived one has, as any part of it (the repository's `_refuse_twin`).
    `before` — what the row said: an edit that only respells its own size («2×0,5» → «2x0,5») is no new identity, it is
    refused by an equal spelling alone — two such rows stored before 27.12.2026 stay editable."""
    identities = dict(_twin_identities(tab, fields))
    known_by = _twin_identities
    locked = {*identities, *_part_locks(tab, fields)}
    if before is not None and identities.keys() == dict(_twin_identities(tab, before)).keys():
        identities, known_by = dict(_identities(tab, fields)), _identities
    if keys := sorted(locked):  # one order for every writer: two writers never wait on each other's second key
        uow.tech_operations.lock_identities(family_root(tab).value, keys)
    if not identities:
        return
    for other in uow.tech_operations.list(tab=tab_family(tab), query="", limit=100_000):
        if other.id == self_id:
            continue
        there = known_by(other.tab, {MARK_FIELD: cable_mark(other)} if other.tab in CABLE_TABS else other.fields) \
            if other.tab != TechOperationTab.WIRE else [
                (cable_twin_key(cable_mark(other)) if known_by is _twin_identities else cable_key(cable_mark(other)),
                 f"Кабель «{cable_mark(other)}»")]
        others = dict(there)
        same = next((key for key in identities if key in others), None)
        if same is not None:
            archived = archived_record_reasons(uow)
            if other.id in archived:  # one article, one row: the archived one comes back instead of a second one
                if self_id is not None and tab in TERMINAL_TABS:
                    continue
                raise ExistingRecordError(f"{others[same]} {archived_message(archived[other.id])}", existing_record(other, uow))
            raise ExistingRecordError(
                f"{others[same]} уже есть в базе — вторую такую запись не создаю, откройте имеющуюся", existing_record(other, uow))


def _check_edit_count(edits: tuple[FieldEdit, ...]) -> None:
    if not edits or len(edits) > MAX_ROW_EDITS:
        raise ReferenceValidationError(f"Правок за раз: от 1 до {MAX_ROW_EDITS}")


def open_tables(uow) -> None:
    """Before a command reads its first record: the tables of every base, in one order (the repository's `open_tables`)."""
    if (opened := getattr(uow.tech_operations, "open_tables", None)) is not None:
        opened()


GONE_REASON = "Запись изменена: прежней строки в базе больше нет — откройте заново"


def held_record(record_id: UUID, uow: UnitOfWork) -> TechOperationRecord:
    """The record as the last holder of its registry row left it, read after the caller's `hold`. Deleted while the caller
    waited (a mirror reload) — refused: writing the copy read before the wait would bring the deleted row back."""
    record = uow.tech_operations.get(record_id)
    if record is None:
        raise StaleRecordError(GONE_REASON)
    return record


def _editable(record_id: UUID, uow: UnitOfWork, *, primary: bool = True, alone: bool = False,
              edits: Sequence[FieldEdit] = ()) -> TechOperationRecord:
    """The record a writer changes. `primary` — the record the person acts on: its registry row is held first
    (`hold`: «В архив» of it waits or is waited for) and an archived one is refused. A row an edit propagates to
    (`primary=False`: another colour of the mark, another row of the article) is neither held nor checked — the primary
    record's hold took it, and an archived one follows too. `alone` — no cell is written (a stock binding): only its own
    row is held. `edits` — what will be written: a rename also holds the rows of the mark / article it goes to."""
    if primary:
        open_tables(uow)
    record = uow.tech_operations.get(record_id)
    if record is None:
        raise LookupError("Запись справочника не найдена")
    if record.tab not in EDITABLE_TABS:
        raise ReferenceValidationError("База только для просмотра")
    if primary and record.tab in ARCHIVABLE_TABS:
        if alone:
            hold_records(uow, [record_id])
        else:
            hold_group(record, uow, edits)
        record = held_record(record_id, uow)
        refuse_archived(record, uow, fresh=True)
    return record


def _group_key(record: TechOperationRecord) -> tuple[str, str] | None:
    """What the rows an edit writes together share: the mark of a монтажный wire (its colours), the article of a
    БД.КОАКС row (its cables); None — the edit writes the row alone."""
    if record.cable_kind == CableKind.WIRE.value and (mark := cable_key(cable_mark(record))):
        return ("wire", mark)
    if record.tab == TechOperationTab.COAX and (article := _coax_article(record.fields)):
        return ("coax", article)
    return None


def hold_records(uow, record_ids) -> None:
    """The registry rows of these records, one statement in id order (`hold`)."""
    if (hold := getattr(uow.tech_operations, "hold", None)) is not None:
        hold(set(record_ids))


def hold_group(record: TechOperationRecord, uow, edits: Sequence[FieldEdit] = ()) -> None:
    """Hold the record and every row its edit writes (`_group_key`): two edits of two colours of one mark, or of two rows
    of one article, take the same rows in the same order; an edit that renames the mark / article (`edits`) — the rows of
    both, at once. A load has already taken them for all its rows (`hold_load`); where nothing is locked (SQLite, a dry
    run) the base is not read for it either."""
    ops = uow.tech_operations
    if not getattr(ops, "locks", False) or record.id in getattr(ops, "load_held", ()):
        return
    typed = {**record.fields, **{edit.field: str(edit.value or "").strip() for edit in edits}}
    keys = {_group_key(replace(record, fields=fields))
            for fields in (record.fields, typed, sync_schema_fields(record.tab.value, typed))} - {None}
    others = ops.list(tab=record.tab, query="", limit=100_000) if keys else []
    hold_records(uow, {record.id, *(other.id for other in others if _group_key(other) in keys)})


def hold_load(uow, records: Sequence[TechOperationRecord], record_ids, marks: Iterable[str] = (),
              articles: Iterable[str] = ()) -> None:
    """A load, before its first write: every row it will write — the changed rows (`record_ids`) and those they follow to —
    in ONE statement, over the rows of the base it has already read (`records`, the archived among them). The marks /
    articles found are kept for the load (`load_groups`), so a row does not read the whole base again for its siblings.
    `marks` — the marks of the монтажные wires the load adds: a new colour writes the mark's structure into the others.
    `articles` — the articles of the БД.КОАКС rows it adds: an archived row of the article may follow a new one."""
    wanted = set(record_ids)
    groups: dict[tuple[str, str], set[UUID]] = {
        key: set() for record in records if record.id in wanted and (key := _group_key(record)) is not None}
    groups.update({("wire", key): set() for mark in marks if (key := cable_key(mark))})
    groups.update({("coax", key): set() for article in articles if (key := _coax_article({"coaxArticle": article}))})
    if not wanted and not groups:
        return
    for record in records:
        if (key := _group_key(record)) in groups:
            groups[key].add(record.id)
    hold_records(uow, wanted.union(*groups.values()))
    uow.tech_operations.load_held = frozenset(wanted)
    uow.tech_operations.load_groups = groups


def load_keys(tab: TechOperationTab, row: Mapping[str, str]) -> set[str]:
    """The identity locks a row of a file takes when it is written. A file names the sheet's columns («Артикул контакта
    (REEL)»), the identity is the schema value they fill (`terArticle`): both readings, so an old key never hides a new
    column."""
    if tab in CABLE_TABS:
        return {cable_twin_key(row.get(MARK_FIELD))} - {""}
    synced = sync_schema_fields(tab.value, {name: str(value or "").strip() for name, value in row.items()})
    if tab == TechOperationTab.OPERATION:
        return {code.casefold() for fields in (row, synced) if (code := operation_code(fields))}
    return {key for fields in (row, synced) for key in (*(key for key, _words in _twin_identities(tab, fields)), *_part_locks(tab, fields))}


def lock_new_identities(uow, tab: TechOperationTab, rows: Iterable[Mapping[str, str]]) -> None:
    """A load, after its rows are held and before the base is read again: the identities of the rows it adds, all at once in
    one order — two loads of one new key, or a load and «Сохранить запись», come one after the other and the second sees
    the first one's row. The same locks one new record takes (`_check_unique`, a монтажный wire's mark, an operation's
    code)."""
    if keys := sorted({key for row in rows for key in load_keys(tab, row)}):
        uow.tech_operations.lock_identities(family_root(tab).value, keys)


def row_name(record: TechOperationRecord) -> str:
    """A row of a mark / an article in one line: the mark and its colour, the connector and its cable."""
    names = (cable_mark(record), record.fields.get(WIRE_COLOR_FIELD)) if record.tab in CABLE_TABS else \
        (record.fields.get("coaxArticle") or record.fields.get("Артикул"), record.fields.get("coaxWire") or record.fields.get("Провод"))
    return " · ".join(text for name in names if (text := str(name or "").strip()))


def _note_archived(record: TechOperationRecord, uow) -> None:
    """The archived rows a load wrote along with the rows of its file, for its report (`archived_written`, set by a load)."""
    written = getattr(uow.tech_operations, "archived_written", None)
    if written is not None and record.id in archive_of(uow):
        written[record.id] = row_name(record)


@contextlib.contextmanager
def archived_written_here(uow) -> Iterator[dict[UUID, str]]:
    """The archived rows written inside the block — for the journal event of the one record that caused them; they stay in
    the load's report too. Outside a load — empty."""
    ops = uow.tech_operations
    outer = getattr(ops, "archived_written", None)
    here: dict[UUID, str] = {}
    if outer is None:
        yield here
        return
    ops.archived_written = here
    try:
        yield here
        outer.update(here)
    finally:
        ops.archived_written = outer


def archived_detail(written: Mapping[UUID, str]) -> dict[str, list[str]]:
    """The journal detail `archived_rows`; nothing written — no key."""
    return {"archived_rows": list(written.values())[:AUDIT_KEYS_MAX]} if written else {}


def _join_group(record: TechOperationRecord, uow) -> None:
    """A row the load has just created or given another mark is a sibling for the rows after it."""
    groups = getattr(uow.tech_operations, "load_groups", None)
    if groups is not None and (key := _group_key(record)) in groups:
        groups[key].add(record.id)


@contextlib.contextmanager
def row_savepoint(uow: UnitOfWork) -> Iterator[None]:
    """One loaded row: what it wrote is undone when it is refused, the rows before it stay (the Excel roundtrip and the
    row import)."""
    session = getattr(uow, "session", None)
    if session is None:
        yield
        return
    session.flush()
    connection = session.connection()
    raw = getattr(connection.connection, "dbapi_connection", None)
    if connection.dialect.name == "sqlite" and not getattr(raw, "in_transaction", True):
        # pysqlite opens its transaction only at the first write: a SAVEPOINT before it would be the transaction
        # itself, and its RELEASE a commit — a dry run would write. Open it first (preview.db and the tests are SQLite).
        connection.exec_driver_sql("BEGIN")
    written = getattr(uow.tech_operations, "archived_written", None)
    before = dict(written or {})
    try:
        with session.begin_nested():
            yield
    except BaseException:
        if written is not None:  # undone with the row: not in the report either
            written.clear()
            written.update(before)
        raise


def _without_empty_cable_columns(tab: TechOperationTab, fields: dict[str, str]) -> dict[str, str]:
    """БД.КОАКС (owner 16.10.2026): a connector row carries no D1–D3 — an emptied one leaves the row's fields."""
    if tab != TechOperationTab.COAX:
        return fields
    return {key: value for key, value in fields.items() if not (is_coax_cable_column(key) and not str(value or "").strip())}


def _row_own_columns(record: TechOperationRecord, uow: UnitOfWork) -> list[str]:
    """The owner's columns of the record's base; a cable base: also the columns removed from it 25.10.2026
    (`CABLE_WRITABLE`: an existing row still takes them — provenance, journals)."""
    return [*custom_columns(record.tab, uow), *(CABLE_WRITABLE[record.cable_kind] if record.tab in CABLE_TABS else ())]


def shown_fields(tab: TechOperationTab, fields: Mapping[str, str]) -> Mapping[str, str]:
    """A record's cells as the base is read (`GET /tech-operations`): БД.ТЕР — the crimp heights and pull forces in one
    canonical text, the row keeps its own spelling; every other base — as stored."""
    return normalize_terminal_fields(fields) if tab in TERMINAL_TABS else fields


def still_says(tab: TechOperationTab, name: str, stored: object, old: object) -> bool:
    """The version check of a cell: `old` — what the person who writes it saw — is the cell as it is read
    (`shown_fields`) or as it is stored; the spaces around don't count."""
    text = "" if stored is None else str(stored)
    return str(old or "").strip() in (text.strip(), shown_fields(tab, {name: text})[name].strip())


def _edit_in(record_id: UUID, edits: tuple[FieldEdit, ...], now: datetime, uow: UnitOfWork,
             siblings: bool = True, primary: bool = True) -> tuple[TechOperationRecord, TechOperationRecord]:
    """The row edit inside an open unit of work (nothing committed): returns the record before and after. A монтажный
    wire's cells of the mark follow to the rows of its other colours (`siblings`, `_same_wire_mark`); `primary=False` —
    this row is such a follower (see `_editable`)."""
    record = _editable(record_id, uow, primary=primary, edits=edits)
    fields = dict(record.fields)
    display = record.display_text
    refused: list[str] = []
    stored = stored_schema_keys(record.tab.value)
    own_columns: list[str] | None = None  # the owner's columns: a row that came from a mirror reload may lack one
    for edit in edits:
        if edit.field not in record.fields and own_columns is None:
            own_columns = _row_own_columns(record, uow)
        known = (edit.field in record.fields or edit.field in stored or edit.field in (own_columns or ())
                 or (record.tab in MATERIAL_TABS and edit.field in (*BASE_COLUMNS[TechOperationTab.MATERIAL],
                                                                                *BASE_COLUMNS[record.tab], "Раздел оболочек"))
                 or (record.tab in EQUIPMENT_TABS and edit.field in (*NAME_KEYS, *EXTRA_KEYS, *CATALOG_COLUMNS[record.tab.value]))
                 or (record.tab == TechOperationTab.COAX and edit.field in _coax_card_columns()))
        if not known:
            refused.append(f"{edit.field}: поля нет в записи")
            continue
        try:
            value = _clean_cell(edit.value)
        except ReferenceValidationError as error:
            refused.append(f"{edit.field}: {error}")
            continue
        if not still_says(record.tab, edit.field, fields.get(edit.field), edit.old):
            refused.append(f"{edit.field}: запись уже поменяли — откройте её заново")
            continue
        if record.tab == TechOperationTab.COAX and is_coax_cable_column(edit.field) and value:
            refused.append(f"{edit.field}: {COAX_CABLE_DIAMETERS_REASON}")
            continue
        if display == fields.get(edit.field) and value:
            display = value
        fields[edit.field] = value
    if refused:
        raise StaleRecordError("Не записано ничего — отклонено полей: " + str(len(refused)) + "; " + "; ".join(refused))
    if record.tab in EQUIPMENT_TABS:
        others = [item for item in _equipment_rows(uow)]
        before_base = fields_base(record.fields)
        fields = sync_name_edits(record.fields, fields, (edit.field for edit in edits))
        fields = prepare_equipment(fields, others, self_id=record.id, creating=False, previous=record.fields)
        if before_base == record.fields.get(BASE_KEY, "") and fields_base(fields) != fields.get(BASE_KEY):
            fields[BASE_KEY] = fields_base(fields)
    # A sheet column edit also moves the schema value the generator reads (Название → opName); a schema value edited
    # (the generator's «Записать в БД»: terLMinus) goes to its sheet column too, else the sync takes it back.
    edited = {edit.field for edit in edits}
    twins_by_key = terminal_field_twins(fields) if record.tab in TERMINAL_TABS else {}
    for twins in twins_by_key.values():
        values = {fields[name] for name in twins if name in edited}
        if len(values) > 1:
            raise StaleRecordError("Не записано ничего — значения одного поля расходятся: " + ", ".join(twins))
        if values:
            value = next(iter(values))
            fields.update(dict.fromkeys(twins, value))
    for key, column in schema_columns(record.tab.value, record.fields).items():
        if key in edited and column not in edited:
            fields[column] = fields[key]
    synced = sync_schema_fields(record.tab.value, fields)
    keys = schema_keys(record.tab.value)
    fields = {key: (fields[key] if key in keys and key in edited else value) for key, value in synced.items()}
    for key, twins in twins_by_key.items():
        if edited.intersection(twins):
            fields.update(dict.fromkeys(twins, fields[key]))  # keep normalized card values equal too (material)
    fields = _without_empty_cable_columns(record.tab, fields)
    _check_terminal_card(record.tab, fields)
    if record.tab == TechOperationTab.OPERATION:
        _check_operation_code(record, fields, uow)
        _check_operation_grade(fields)
    display = schema_display_text(record.tab.value, fields) or display
    if record.tab in EQUIPMENT_TABS:
        display = updated_display(record, fields, display)
    updated = replace(record, fields=fields, display_text=display, edited_in_erp=True,
                      tab=equipment_tab(fields) if record.tab in EQUIPMENT_TABS else record.tab)
    updated = replace(updated, normalized_search=_search_text(updated))
    updated = prepare_material(updated, previous=record.fields)
    updated = replace(updated, fields=_check_numbers(record.tab, record.fields, updated.fields))
    updated = replace(updated, normalized_search=_search_text(updated))
    _check_material_group(updated.tab, updated.fields, edited)
    _check_core_colors(record.cable_kind if record.tab in CABLE_TABS else None, updated.fields, edited)
    if (_identities(record.tab, record.fields), _part_locks(record.tab, record.fields)) \
            != (_identities(record.tab, updated.fields), _part_locks(record.tab, updated.fields)):  # a terminal — its BAG article too
        _check_unique(record.tab, updated.fields, uow, record.id, record.fields)
    if record.cable_kind == CableKind.WIRE.value and edited & {MARK_FIELD, WIRE_COLOR_FIELD}:
        # the rows are held already; then the mark, as a new wire and a load take it: of two writers of one mark × colour
        # the second waits, reads the row of the first and is refused in words (past the lock — by the UNIQUE of 0284)
        _lock_identity(uow, record.tab, cable_twin_key(updated.fields.get(MARK_FIELD)))
        _check_wire_row(updated.fields, uow, record.id, record.fields)
    if record.tab in CABLE_TABS and MARK_FIELD in edited:
        _check_mark_kept(record, updated, uow)
    uow.tech_operations.save(updated)
    _join_group(updated, uow)
    if not primary:
        _note_archived(updated, uow)
    if siblings and record.tab in CABLE_TABS and edited & {MARK_FIELD, *MIRRORED_FIELDS}:
        # the row the person edits moves the mark's structure; a colour that follows it has cells of its own that may
        # differ (an archived one) — they are not the structure's
        _follow_wire_edit(uow, record, updated, edited, now)
    if siblings:
        _same_wire_mark(record, updated, now, uow)
    return record, updated


# --- «Монтажные провода»: one row per colour (owner 20.10.2026) ---

def _check_cable_mark(tab: TechOperationTab, fields: Mapping[str, str]) -> None:
    """REF-W09: a new cable of any base has a mark; the rows stored without one stay editable."""
    if tab in CABLE_TABS and not cable_key(fields.get(MARK_FIELD)):
        raise ReferenceValidationError(NO_MARK_REASON)


_PLACES_NAMED = 5


def connectors_of_mark(mark: str, uow: UnitOfWork) -> list[tuple[UUID, str, str]]:
    """The БД.КОАКС rows made for the cable `mark`, the archived ones too (the ETK build reads them): (id, article, the
    cable as the row names it)."""
    found = []
    for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=100_000):
        wire = str(record.fields.get("coaxWire") or record.fields.get("Провод") or "").strip()
        if cable_key(wire) == cable_key(mark):
            found.append((record.id, str(record.fields.get("coaxArticle") or record.fields.get("Артикул") or record.display_text).strip(), wire))
    return found


def _lock_diameters(uow: UnitOfWork, *keys: str) -> None:
    """The D rows of these cable keys belong to one writer until the transaction ends — taken before they are read: a
    rename and a save of D1–D3, or two saves of a cable without a row yet, come one after the other. A rename reads every
    card under this lock, so the wait has its limit (`LOCK_WAIT`): «запись занята», not a hang."""
    if getattr(uow.tech_operations, "locks", False):
        uow.tech_operations.wait_briefly()
    uow.tech_operations.lock_identities("diameters", sorted(set(keys)))


def _check_mark_kept(before: TechOperationRecord, updated: TechOperationRecord, uow: UnitOfWork) -> None:
    """A cable given another mark. D1–D3, the maker's card and the connectors of a coax cable are joined to it by the
    mark (`cable_key`: a respelling «RG316» → «RG-316» is found as before), and so do the cards find them:
    - the D row goes along, renamed in the same transaction — unless somebody names the old mark: a connector, the
      maker's card, an ETK, a kit set, a draft (`uow.cable_marks`) would lose the diameters without a word, so the rename
      is refused with their list; so is one that only leaves the maker's card behind;
    - the new mark has D1–D3 of its own: the cable has those, when they are the same numbers, and the old row stays for
      whoever names it; other numbers — refused, nobody here can say which are right."""
    old, new = cable_mark(before), str(updated.fields.get(MARK_FIELD) or "").strip()
    if str(before.fields.get(MARK_FIELD) or "").strip() and not cable_key(new):
        raise ReferenceValidationError(NO_MARK_REASON)
    if before.tab != TechOperationTab.CAB_COAX or not cable_key(new) or cable_key(old) == cable_key(new):
        return
    ops, keys = uow.tech_operations, (cable_key(old), cable_key(new))
    _lock_diameters(uow, *keys)
    ids = [record.id for record in ops.list(tab=TechOperationTab.KAB_COAX, query="", limit=100_000)
           if cable_key(dia_cable(record)) in keys]
    hold_records(uow, ids)
    rows = [held_record(record_id, uow) for record_id in ids]
    index = diameter_index(rows)
    own, there = (index.get(key) for key in keys)
    moves = own is not None and there is None
    cards = {card.name_key: card.name for card in uow.cable_structure.cards()}
    card = cards.get(keys[0]) if moves or keys[1] not in cards else None
    named = connectors_of_mark(old, uow) if moves or card else []
    places: list[str] = []
    if moves:
        if (marks := getattr(uow, "cable_marks", None)) is None:
            raise ReferenceValidationError(f"Марка: где названа «{old}», здесь не проверить — диаметры D1–D3 остались бы без ЭТК")
        places = marks.places(old)
    if card or named or places:
        def listed(names: Iterable[str]) -> str:
            names = list(dict.fromkeys(names))
            return ", ".join(names[:_PLACES_NAMED]) + (f" и ещё {len(names) - _PLACES_NAMED}" if len(names) > _PLACES_NAMED else "")

        by = [*([f"карточка кабеля «{card}»"] if card else []),
              *([f"разъёмы {listed(f'«{article}»' for _id, article, _wire in named)}"] if named else []),
              *([listed(places)] if places else [])]
        way = ("Заведите новую запись под новой маркой" if card or places
               else "Сначала поправьте марку у разъёмов или заведите новую запись под новой маркой")
        raise CableMarkInUseError(
            f"Марка: «{old}» не меняется на «{new}» — эту марку называют {', '.join(by)}: после замены они не нашли бы "
            f"кабель и его диаметры D1–D3. {way}", named, places)
    if own is None:
        return
    if there is not None:
        values = [[str(record.fields.get(name) or "").strip().replace(",", ".") for name in DIAMETERS] for record in (own, there)]
        if values[0] != values[1]:
            shown = ["; ".join(f"{name} {value or '—'}" for name, value in zip(DIAMETERS, given)) for given in values]
            raise ReferenceValidationError(
                f"Марка: у «{new}» уже есть свои диаметры ({shown[1]}), а у «{old}» другие ({shown[0]}) — сделайте их "
                "одинаковыми, потом меняйте марку")
        return
    for record in rows:  # every row of the old mark: the lookup takes the last of its key
        name = "Кабель" if "Кабель" in record.fields else next(iter(record.fields))
        moved = replace(record, display_text=new, fields={**record.fields, name: new}, edited_in_erp=True)
        ops.save(replace(moved, normalized_search=_search_text(moved)))


MOVED_COLORS_REASON = "В «Цвет» несколько цветов — оставьте один и перенесите снова"


def wires_by_identity(uow: UnitOfWork) -> dict[tuple[str, str], TechOperationRecord]:
    """The монтажный rows by mark × colour (`wire_twin_key`), the first of a key: the base of the wires a load adds, read
    ONCE per load — `_check_wire_row` reads it for every row, a load of N wires read it N times."""
    found: dict[tuple[str, str], TechOperationRecord] = {}
    for record in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100_000):
        if record.cable_kind == CableKind.WIRE.value:
            found.setdefault(wire_twin_key(record.fields, cable_mark(record)), record)
    return found


def _wire_twin(fields: Mapping[str, str], uow: UnitOfWork, self_id: UUID | None = None, before: Mapping[str, str] | None = None,
               known: Callable[[], Mapping[tuple[str, str], TechOperationRecord]] | None = None) -> TechOperationRecord | None:
    """The other монтажный row with this mark and colour, the archived ones among them (`_check_wire_row`)."""
    key_of = wire_identity if before is not None and wire_twin_key(before) == wire_twin_key(fields) else wire_twin_key
    identity = key_of(fields)
    if not identity[0]:
        return None
    if known is not None:
        return known().get(identity)
    return next((row for row in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100_000)
                 if row.id != self_id and row.cable_kind == CableKind.WIRE.value and key_of(row.fields, cable_mark(row)) == identity), None)


def _check_moved_wire(fields: Mapping[str, str], uow: UnitOfWork, self_id: UUID) -> None:
    """A cable moved into «Монтажные»: the rule of `_check_wire_row` in the words of a move — the cable stays where it is,
    nothing is being made anew, and an archived wire brought back would refuse it just the same."""
    if len(split_colors(fields.get(WIRE_COLOR_FIELD))) > 1:
        raise ReferenceValidationError(MOVED_COLORS_REASON)
    if (other := _wire_twin(fields, uow, self_id)) is None:
        return
    reason = archived_record_reasons(uow).get(other.id)
    shelved = "" if reason is None else ", запись в архиве" + (f" (причина: {reason})" if reason else "")
    raise ExistingRecordError(
        f"В «Монтажных проводах» уже есть «{cable_mark(other)}» {wire_color_words(fields)}{shelved} — перенести нельзя: "
        "у каждого цвета марки одна строка", existing_record(other, uow))


def _check_wire_row(fields: Mapping[str, str], uow: UnitOfWork, self_id: UUID | None = None,
                    before: Mapping[str, str] | None = None,
                    known: Callable[[], Mapping[tuple[str, str], TechOperationRecord]] | None = None) -> None:
    """A монтажный wire row holds one colour, and no other монтажный row has its mark (the size folded, `wire_twin_key`)
    and colour. `before` — what the row said: a respelling of its own size is refused by an equal spelling alone
    (`_check_unique`). Read under the transaction of the write. `known` — a new row of a load: the rows already there
    (`wires_by_identity`), kept by the load."""
    check_wire_color(fields.get(WIRE_COLOR_FIELD))
    if (other := _wire_twin(fields, uow, self_id, before, known)) is None:
        return
    archived = archived_record_reasons(uow)
    if other.id in archived:
        raise ExistingRecordError(f"Провод «{cable_mark(other)}» {wire_color_words(fields)} {archived_message(archived[other.id])}",
                                  existing_record(other, uow))
    raise ExistingRecordError(wire_taken_words(cable_mark(other), fields), existing_record(other, uow))


def wire_siblings(record: TechOperationRecord, uow: UnitOfWork) -> list[TechOperationRecord]:
    """The other rows of a монтажный wire's mark (its other colours)."""
    key = cable_key(cable_mark(record))
    if record.cable_kind != CableKind.WIRE.value or not key:
        return []
    in_load = (getattr(uow.tech_operations, "load_groups", None) or {}).get(("wire", key))
    rows = (uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100_000) if in_load is None
            else [row for item in sorted(in_load, key=str) if (row := uow.tech_operations.get(item)) is not None])
    return [other for other in rows
            if other.id != record.id and other.cable_kind == CableKind.WIRE.value and cable_key(cable_mark(other)) == key]


def _same_wire_mark(before: TechOperationRecord, updated: TechOperationRecord, now: datetime, uow: UnitOfWork) -> int:
    """Writes the changed cells of the mark (every cell but the colour and the offer, `WIRE_ROW_OWN`) into the rows of
    its other colours the way the cell is written, so the rows of a mark stay equal — an archived colour too: a card that
    names it still reads it. Returns the rows written."""
    names = [name for name, value in updated.fields.items()
             if name not in WIRE_ROW_OWN and before.fields.get(name, "") != value]
    if not names or cable_key(cable_mark(before)) != cable_key(cable_mark(updated)):
        return 0
    written = 0
    for sibling in wire_siblings(updated, uow):
        follow = tuple(FieldEdit(name, sibling.fields.get(name, ""), updated.fields[name]) for name in names
                       if sibling.fields.get(name, "") != updated.fields[name])
        if follow:
            _edit_in(sibling.id, follow, now, uow, siblings=False, primary=False)
            written += 1
    return written


# БД.КОАКС (владелец 19.10.2026: «у одного артикула не могут быть разные значения»): строка — разъём × кабель, свойства
# разъёма у всех строк артикула одни. Своё у строки — только кабель и предложение продавца (ссылка, цена, дата цены),
# наименование, примечание и источник.
COAX_ROW_OWN = frozenset({"Артикул", "coaxArticle", "Провод", "coaxWire", "Наименование", "Ссылка", "Цена, ₽", "Дата цены",
                          "Примечание", "Источник данных"})


def is_pair_cell(tab: TechOperationTab, name: object) -> bool:
    """«HEX обжима, мм» of a БД.КОАКС row: the die of the ferrule on THIS cable (S-111F: RG-58 — 5,41, RG-174 — other), so
    neither a load nor «Вернуть из архива» carries it to the row of another cable. An edit of the cell in the form still
    writes the article's rows, as before the archive."""
    return tab == TechOperationTab.COAX and str(name or "").strip().casefold().startswith("hex")


def _coax_article(fields: Mapping[str, str]) -> str:
    return " ".join(str(fields.get("coaxArticle") or fields.get("Артикул") or "").casefold().split())


def article_siblings(record: TechOperationRecord, uow: UnitOfWork) -> list[TechOperationRecord]:
    """The other БД.КОАКС rows of the connector's article, the archived ones among them (a load reads only the rows it
    has taken, `load_groups`)."""
    article = _coax_article(record.fields)
    if record.tab != TechOperationTab.COAX or not article:
        return []
    in_load = (getattr(uow.tech_operations, "load_groups", None) or {}).get(("coax", article))
    rows = (uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=100_000) if in_load is None
            else [row for item in sorted(in_load, key=str) if (row := uow.tech_operations.get(item)) is not None])
    return [other for other in rows if other.id != record.id and _coax_article(other.fields) == article]


def _write_property(updated: TechOperationRecord, sibling: TechOperationRecord, names: Iterable[str], known: set[str],
                    now: datetime, uow: UnitOfWork) -> bool:
    """The connector's cells `names` of `updated` into another row of its article, the way a cell is written."""
    follow = tuple(FieldEdit(name, sibling.fields.get(name, ""), updated.fields.get(name, "")) for name in names
                   if (name in sibling.fields or name in known) and sibling.fields.get(name, "") != updated.fields.get(name, ""))
    if follow:
        _edit_in(sibling.id, follow, now, uow, primary=False)
    return bool(follow)


def _archived_follow_load(before: Mapping[str, str] | None, updated: TechOperationRecord, archived, now: datetime,
                          uow: UnitOfWork) -> int:
    """A БД.КОАКС row written alone: a load (API, Excel) writes the rows its file names, a new row is one row
    (`before` None). The other ACTIVE rows of the article are not touched, as before the archive. An archived one no file
    can name, and the ETK build, the worst КСВ and the depth «all rows agree» still read it: its cell takes the written
    value once no active row of the article holds the archived cell's own value — the readers then see only values active
    rows hold. The cable pair's own cells (`is_pair_cell`) never. Returns the rows written."""
    article = _coax_article(updated.fields)
    if updated.tab != TechOperationTab.COAX or not archived or not article:
        return 0
    if before is not None and _coax_article(before) != article:
        return 0
    in_load = (getattr(uow.tech_operations, "load_groups", None) or {}).get(("coax", article))
    if in_load is not None and not any(item in archived for item in in_load):
        return 0  # nothing of the article is archived: no row is read again
    names = [name for name, value in updated.fields.items() if name not in COAX_ROW_OWN
             and not is_pair_cell(updated.tab, name) and (before or {}).get(name, "") != value]
    if not names:
        return 0
    others = article_siblings(updated, uow)
    active = [updated, *(other for other in others if other.id not in archived)]
    known = set(_coax_card_columns()) | set(custom_columns(updated.tab, uow))
    return sum(_write_property(updated, shelved, [
        name for name in names if all(row.fields.get(name, "") != shelved.fields.get(name, "") for row in active)
    ], known, now, uow) for shelved in others if shelved.id in archived)


def _same_article(updated: TechOperationRecord, edits: tuple[FieldEdit, ...], now: datetime, uow: UnitOfWork) -> int:
    """Пишет правленые свойства разъёма в остальные строки того же артикула (тем же путём, что ячейку), архивные тоже: их
    читает сборка ЭТК; возвращает, сколько строк поправлено. Не БД.КОАКС или правка только своих полей строки — ничего."""
    if updated.tab != TechOperationTab.COAX:
        return 0
    names = [edit.field for edit in edits if edit.field not in COAX_ROW_OWN]
    if not names:
        return 0
    known = set(_coax_card_columns()) | set(custom_columns(updated.tab, uow))
    return sum(_write_property(updated, sibling, names, known, now, uow) for sibling in article_siblings(updated, uow))


def edit_record(command: EditRecordCommand, uow: UnitOfWork) -> TechOperationRecord:
    """A row edit; a cable form's save also carries D1–D3, the structure and the move to another base — one transaction
    (REFA-04): a refusal of any part leaves the row, its structure and its D row as they were."""
    extras = command.hookup is not None or command.diameters is not None or command.move_to is not None
    if command.edits or not extras:
        _check_edit_count(command.edits)
    if not extras:
        return _edit_only(command, uow)
    with uow:
        record = _editable(command.record_id, uow, edits=command.edits)
        if (diameters := command.diameters) is not None:
            if record.tab != TechOperationTab.CAB_COAX:
                raise ReferenceValidationError("D1–D3 задаются только коаксиальному кабелю")
            set_coax_diameters_in(SetCoaxDiametersCommand(
                cable=cable_mark(record), dia_id=diameters.dia_id, old=diameters.old, value=diameters.value,
                actor=command.actor, now=command.now,
            ), uow)
        updated = record
        if command.edits:
            record, updated = _edit_in(command.record_id, command.edits, command.now, uow)
            _same_article(updated, command.edits, command.now, uow)
            _audit("references.tech_record_edited", command.actor, command.now, {
                "record_id": str(record.id), "tab": record.tab.value,
                "fields": [edit.field for edit in command.edits],
            }, uow)
        if (hookup := command.hookup) is not None:
            if updated.tab != TechOperationTab.WIRE:
                raise ReferenceValidationError("Строение задаётся только монтажному проводу")
            _wire, updated = save_hookup_in(SaveHookupCommand(
                record_id=updated.id, series=hookup.series, gauge_id=hookup.gauge_id, insulation=hookup.insulation,
                outer_d_mm=hookup.outer_d_mm, voltage_v=hookup.voltage_v, temp_min_c=hookup.temp_min_c,
                temp_max_c=hookup.temp_max_c, old=hookup.old, actor=command.actor, now=command.now,
                conductor_material=hookup.conductor_material, insulation_thickness_mm=hookup.insulation_thickness_mm,
            ), uow)
        if command.move_to is not None:
            updated, _moved = _move_in(MoveRecordCommand(updated.id, command.move_to, command.actor, command.now), uow)
        updated = uow.tech_operations.get(updated.id) or updated
        uow.commit()
    return updated


def _edit_only(command: EditRecordCommand, uow: UnitOfWork) -> TechOperationRecord:
    with uow:
        open_tables(uow)
        record = uow.tech_operations.get(command.record_id)
        if record is not None and record.tab == TechOperationTab.MEASURING:
            catalog = getattr(uow, "instrument_catalog", None)
            if catalog is None:
                raise ReferenceValidationError("Используйте единый реестр СИ")
            if command.version is None:
                raise StaleRecordError("Для изменения СИ нужна версия записи — откройте её заново")
            updated = catalog.edit_values(command.record_id, command.edits, command.actor, command.now,
                                          custom_columns(TechOperationTab.MEASURING, uow), version=command.version)
            uow.commit()
            return updated
        record, updated = _edit_in(command.record_id, command.edits, command.now, uow)
        _same_article(updated, command.edits, command.now, uow)
        updated = uow.tech_operations.get(updated.id) or updated
        _audit("references.tech_record_edited", command.actor, command.now, {
            "record_id": str(record.id), "tab": record.tab.value,
            "fields": [edit.field for edit in command.edits],
        }, uow)
        uow.commit()
    return updated


# --- «+ Столбец»: the owner's own column of a table (owner 14.10.2026: «добавить свои столбцы») ---

def custom_columns(tab: TechOperationTab, uow: UnitOfWork) -> list[str]:
    """The columns the owner added to the tab, in the order added — each tab its own (owner 28.10.2026: «каждая
    вкладка в БД — это отдельная таблица БД»)."""
    references = getattr(uow, "references", None)  # the workflows' units of work carry no maps: no own columns there
    if tab not in CUSTOM_COLUMN_TABS or references is None:
        return []
    prefix = custom_column_prefix(tab)
    own = [entry for entry in references.list() if entry.kind == ReferenceKind.CUSTOM_COLUMN and entry.key.startswith(prefix)]
    return list(dict.fromkeys(entry.value for entry in sorted(own, key=lambda entry: entry.position)))


def removed_columns(tab: TechOperationTab, uow: UnitOfWork) -> set[str]:
    if tab not in MATERIAL_CATALOG_TABS:
        return set()
    return {column_identity(tab, entry.value) for entry in uow.references.list() if entry.kind == ReferenceKind.REMOVED_COLUMN
            and entry.key.startswith(custom_column_prefix(tab))}


def material_columns(tab: TechOperationTab, uow: UnitOfWork) -> list[str]:
    """Independent catalog schema; omitted values remain editable on the record card."""
    removed = removed_columns(tab, uow)
    return list(dict.fromkeys(name for name in (*BASE_COLUMNS[tab], *custom_columns(tab, uow))
                              if name not in removed))


def cable_custom_columns(uow: UnitOfWork) -> list[str]:
    """The owner's columns of every cable base, each name once (a load of the БД.ПРОВ sheet takes any of them)."""
    return list(dict.fromkeys(name for tab in CABLE_TABS for name in custom_columns(tab, uow)))


def _coax_card_columns() -> tuple[str, ...]:
    """БД.КОАКС card columns (a load may bring them before a row has them): a cell of any row takes them."""
    from .importers import COAX_CARD_COLUMNS
    return COAX_CARD_COLUMNS


def _check_column_tab(tab: TechOperationTab) -> None:
    if tab not in CUSTOM_COLUMN_TABS:
        raise ReferenceValidationError("В этой таблице свои столбцы не добавляются")


def _folded(name: str) -> str:
    return " ".join(str(name).casefold().split())


def _dropped_columns(tab: TechOperationTab) -> frozenset[str]:
    """The columns removed from a table (owner 25.10.2026): «+ Столбец» does not bring them back."""
    if tab in CABLE_TABS:
        return CABLE_DROPPED[CABLE_KIND_BY_TAB[tab]]
    return COAX_DROPPED_COLUMNS if tab == TechOperationTab.COAX else frozenset()


def _taken_names(tab: TechOperationTab, records: Sequence[TechOperationRecord], uow: UnitOfWork) -> set[str]:
    """Every name the tab already uses as a column or a schema value (folded), the owner's own columns included."""
    base = CABLE_WRITABLE[CABLE_KIND_BY_TAB[tab]] if tab in CABLE_TABS else BASE_COLUMNS.get(tab, ())
    names = set(base) | set(schema_keys(tab.value)) | set(stored_schema_keys(tab.value))
    if tab in EQUIPMENT_TABS:
        names |= set(CATALOG_COLUMNS[tab.value])
    if tab == TechOperationTab.MEASURING and getattr(uow, "instrument_catalog", None) is not None:
        names |= uow.instrument_catalog.reserved_columns
    if tab in MATERIAL_CATALOG_TABS:
        names |= DERIVED_COLUMN_TITLES
    names |= {name for record in records for name in record.fields} | set(custom_columns(tab, uow))
    if tab == TechOperationTab.COAX:
        from .importers import TECH_TABLES
        names |= set(TECH_TABLES["coax"].card_columns)
    # REF-03: and the titles the list shows for them («Series» is «Серия» on screen, `domain.shown_title`)
    return {_folded(name) for name in names} | {_folded(shown_title(name)) for name in names}


@dataclass(frozen=True)
class ColumnCommand:
    tab: TechOperationTab
    name: str
    actor: Actor
    now: datetime
    # Compatibility of the list API (before migration 0165): the base within the family of `tab`.
    cable_kind: CableKind | None = None
    ter_kind: str | None = None


def family_member(tab: TechOperationTab, cable_kind: object = None, ter_kind: str | None = None) -> TechOperationTab:
    """The base a request means: `tab` itself, or — the list API before migration 0165 — the base of the cable kind /
    the БД.ТЕР kind within the family of `tab` (a kind of another family is refused in words)."""
    if cable_kind is not None:
        if tab not in CABLE_TABS:
            raise ReferenceValidationError("Список кабеля бывает только у строки кабелей")
        tab = cable_tab(cable_kind)
    if ter_kind is not None:
        if tab not in TERMINAL_TABS:
            raise ReferenceValidationError("Список «Терминалы / Наконечники» бывает только у строки БД.ТЕР")
        tab = ter_tab(ter_kind)
    return tab


def _column_records(command: ColumnCommand, uow: UnitOfWork) -> tuple[TechOperationTab, list[TechOperationRecord]]:
    """The base of the command and its records — a column of one base is never a cell of another (owner 28.10.2026)."""
    tab = family_member(command.tab, command.cable_kind, command.ter_kind)
    _check_column_tab(tab)
    records = list(uow.tech_operations.list(tab=tab, query="", limit=100_000))
    if records and getattr(uow.tech_operations, "locks", False):
        # every row of the base is written, then the maps (`references.replace`); a move of a cable writes them the other
        # way round — both take the registry rows first, and the rows are read as the last holder left them
        hold_records(uow, [record.id for record in records])
        records = list(uow.tech_operations.list(tab=tab, query="", limit=100_000))
    return tab, records


def add_column(command: ColumnCommand, uow: UnitOfWork) -> int:
    """Adds an empty column to every record of the tab in one transaction; the records are
    marked edited in ERP, so a mirror reload keeps the column. Returns the number of records written."""
    _check_column_tab(command.tab)
    name = " ".join(str(command.name or "").split())
    if not name:
        raise ReferenceValidationError("Назовите столбец")
    if len(name) > MAX_COLUMN_NAME:
        raise ReferenceValidationError(f"Название столбца — не длиннее {MAX_COLUMN_NAME} знаков")
    _clean_cell(name)  # a formula is not a name
    with uow:
        tab, records = _column_records(command, uow)
        derived = next((title for title in DERIVED_COLUMN_TITLES if _folded(title) == _folded(name)), None) \
            if tab in MATERIAL_CATALOG_TABS else None
        if derived:
            name = column_identity(tab, derived)
        if _folded(name) in {_folded(item) for item in _dropped_columns(tab)}:
            raise ReferenceValidationError(f"Столбец «{name}» убран из таблицы (владелец 25.10.2026) — его значения "
                                           "остаются в записях и видны в карточке записи")
        removed = removed_columns(tab, uow)
        taken = _taken_names(tab, records, uow)
        if (_folded(name) in taken or _folded(shown_title(name)) in taken) and name not in removed:
            raise ReferenceValidationError(f"Столбец «{name}» уже есть в таблице")
        if not records and tab not in (*EQUIPMENT_TABS, *MATERIAL_CATALOG_TABS):
            raise ReferenceValidationError("В таблице нет записей — столбцу негде жить")
        for record in records:
            if not derived and name not in record.fields:
                if tab == TechOperationTab.MEASURING:
                    item = uow.instrument_catalog.resolve(record.id)
                    uow.instrument_catalog.update_custom(record.id, {**item.custom_fields, name: ""}, command.actor, command.now)
                else:
                    uow.tech_operations.save(replace(record, fields={**record.fields, name: ""}, edited_in_erp=True))
        there = custom_columns(tab, uow)
        # the last read before the write: `replace` compares with it
        entries = [entry for entry in uow.references.list() if not (
            entry.kind == ReferenceKind.REMOVED_COLUMN and entry.key.startswith(custom_column_prefix(tab))
            and column_identity(tab, entry.value) == name)]
        position = max((entry.position for entry in entries if entry.kind == ReferenceKind.CUSTOM_COLUMN), default=-1) + 1
        if not derived and name not in BASE_COLUMNS.get(tab, ()) and name not in there:
            entries.append(ReferenceEntry.create(ReferenceKind.CUSTOM_COLUMN, custom_column_prefix(tab) + name, name, position))
        uow.references.replace(tuple(entries))
        _audit("references.column_added", command.actor, command.now, {
            "tab": tab.value, "column": name, "records": 0 if derived else len(records)}, uow)
        uow.commit()
    return 0 if derived else len(records)


def remove_column(command: ColumnCommand, uow: UnitOfWork) -> int:
    """Removes the owner's own column of a tab (another tab keeps a column of the same name).
    A column with data goes too (owner 22.10.2026: «снести»): its values are written to the journal event
    `references.column_removed` (record id, title, value), so they can be put back by hand. The base columns are never
    dropped — the generator and the warehouse read them; they are only hidden (`save_column_view`).
    Returns the number of records written."""
    _check_column_tab(command.tab)
    with uow:
        tab, records = _column_records(command, uow)
        if tab in MATERIAL_CATALOG_TABS:
            removable = {*material_columns(tab, uow), *(column_identity(tab, title) for title in DERIVED_COLUMN_TITLES)}
            removable -= removed_columns(tab, uow)
            name = next((item for item in removable if _folded(item) == _folded(column_identity(tab, command.name))), None)
            if name is None:
                raise ReferenceValidationError("Столбца нет в таблице")
            if name == "Наименование":
                raise ReferenceValidationError("Наименование записи удалять нельзя")
            entries = list(uow.references.list())
            entries.append(ReferenceEntry.create(ReferenceKind.REMOVED_COLUMN,
                custom_column_prefix(tab) + name, name, len(entries)))
            uow.references.replace(tuple(entries))
            _audit("references.column_removed", command.actor, command.now,
                   {"tab": tab.value, "column": name, "records": 0, "payload_retained": True}, uow)
            uow.commit()
            return 0
        name = next((item for item in custom_columns(tab, uow) if _folded(item) == _folded(command.name)), None)
        if name is None:
            raise ReferenceValidationError("Удалить можно только свой столбец")
        values = [{"record_id": str(record.id), "title": record.display_text, "value": record.fields[name]}
                  for record in records if str(record.fields.get(name, "")).strip()]
        written = 0
        for record in records:
            if name in record.fields:
                if tab == TechOperationTab.MEASURING:
                    item = uow.instrument_catalog.resolve(record.id)
                    uow.instrument_catalog.update_custom(record.id, {k: v for k, v in item.custom_fields.items() if k != name},
                                                         command.actor, command.now)
                else:
                    uow.tech_operations.save(replace(record, fields={k: v for k, v in record.fields.items() if k != name}, edited_in_erp=True))
                written += 1
        key = custom_column_prefix(tab) + name
        uow.references.replace(tuple(entry for entry in uow.references.list()
                                     if not (entry.kind == ReferenceKind.CUSTOM_COLUMN and entry.key == key)))
        _audit("references.column_removed", command.actor, command.now, {
            "tab": tab.value, "column": name, "records": written, "filled": len(values), "values": values}, uow)
        uow.commit()
    return written


# --- The shared column set of a table (owner 22.10.2026: «показывать все, но выбрать только нужные») ---

COLUMN_VIEW_NAME = re.compile(r"^[a-z0-9:_.\-]{1,64}$")
MAX_VIEW_COLUMNS = 300


@dataclass(frozen=True)
class ViewColumn:
    key: str
    visible: bool


def column_views(uow: UnitOfWork) -> dict[str, list[dict]]:
    """{table view: [{key, visible}] in the saved order}. A table with no shared set is absent."""
    views: dict[str, list[dict]] = {}
    entries = (entry for entry in uow.references.list() if entry.kind == ReferenceKind.COLUMN_VIEW)
    for entry in sorted(entries, key=lambda item: item.position):
        view, _, column = entry.key.partition("|")
        views.setdefault(view, []).append({"key": column, "visible": entry.value == "1"})
    return views


@dataclass(frozen=True)
class SaveColumnViewCommand:
    view: str
    columns: tuple[ViewColumn, ...]
    actor: Actor
    now: datetime


def save_column_view(command: SaveColumnViewCommand, uow: UnitOfWork) -> list[dict]:
    """Sets the shared columns of one table: which are shown and in what order. An empty list drops the shared set (the
    table goes back to its own defaults). Visibility only — no record is touched, so a hidden column still feeds the ETK
    generator and the warehouse; a mirror reload leaves entries of this kind alone (it never replaces `reference_entries`)."""
    if not COLUMN_VIEW_NAME.match(command.view):
        raise ReferenceValidationError("Неизвестная таблица")
    columns = [ViewColumn(" ".join(item.key.split()), item.visible) for item in command.columns]
    if len(columns) > MAX_VIEW_COLUMNS:
        raise ReferenceValidationError("Слишком много столбцов")
    if any(not item.key for item in columns):
        raise ReferenceValidationError("У столбца нет имени")
    if len({item.key.casefold() for item in columns}) != len(columns):
        raise ReferenceValidationError("Столбец указан дважды")
    if columns and not any(item.visible for item in columns):
        raise ReferenceValidationError("Оставьте в таблице хотя бы один столбец")
    with uow:
        _write_column_view(command.view, columns, command.actor, command.now, uow)
        uow.commit()
    return [{"key": item.key, "visible": item.visible} for item in columns]


def _write_column_view(view: str, columns: Sequence[ViewColumn], actor: Actor, now: datetime, uow: UnitOfWork) -> None:
    """The shared set of one table and its journal line, inside an open unit of work; the other tables' sets stay."""
    kept = tuple(entry for entry in uow.references.list()
                 if not (entry.kind == ReferenceKind.COLUMN_VIEW and entry.key.partition("|")[0] == view))
    fresh = tuple(ReferenceEntry.create(ReferenceKind.COLUMN_VIEW, f"{view}|{item.key}", "1" if item.visible else "0", position)
                  for position, item in enumerate(columns))
    entries = kept + fresh
    validate_entries(entries)
    uow.references.replace(entries)
    _audit("references.column_view_saved", actor, now, {
        "view": view, "shown": [item.key for item in columns if item.visible],
        "hidden": [item.key for item in columns if not item.visible]}, uow)


def move_view_columns_first(view: str, columns: Sequence[Sequence[str]], actor: Actor, now: datetime, uow: UnitOfWork,
                            dry_run: bool = True) -> tuple[list[dict], list[dict]]:
    """`columns` go to the front of a table's shared set in the order given (each — the names it may have, the first one the
    set knows); the order of the others and what is shown or hidden stay. The first column is needed, the next ones go when
    the set has them. Returns the set (before, after); equal ones — nothing is written: the table has no shared set, or the
    columns stand there already."""
    with uow:
        before = column_views(uow).get(view, [])
        if not before:
            return [], []
        found = [next((item for name in names for item in before if item["key"].casefold() == name.casefold()), None) for names in columns]
        if found[0] is None:
            raise ReferenceValidationError(f"В общем виде «{view}» нет столбца: {', '.join(columns[0])}")
        front = [item for item in found if item is not None]
        after = [*front, *(item for item in before if not any(item is moved for moved in front))]
        if after != before and not dry_run:
            _write_column_view(view, [ViewColumn(item["key"], item["visible"]) for item in after], actor, now, uow)
            uow.commit()
    return before, after


@dataclass(frozen=True)
class SetCoveringGroupCommand:
    record_id: UUID
    group: str  # «ТУТ» / «ТТК» / «Оплётки» / «Гофра» / «Прочее», or "" — back to the automatic one
    actor: Actor
    now: datetime


def set_covering_group(command: SetCoveringGroupCommand, uow: UnitOfWork) -> TechOperationRecord:
    """«Оболочки»: the manual group of a БД.МАТ row — the cell «Раздел оболочек», created on the first move."""
    from .coverings import OVERRIDE_CHOICES, OVERRIDE_FIELD
    group = command.group.strip()
    if group and group not in OVERRIDE_CHOICES:
        raise ReferenceValidationError("Раздел оболочек: " + ", ".join(OVERRIDE_CHOICES))
    with uow:
        open_tables(uow)
        record = uow.tech_operations.get(command.record_id)
        if record is None:
            raise LookupError("Запись справочника не найдена")
        if record.tab not in MATERIAL_TABS:
            raise ReferenceValidationError("Раздел оболочек есть только у материалов")
        hold_records(uow, [record.id])
        record = held_record(record.id, uow)
        refuse_archived(record, uow, fresh=True)
        fields = {**record.fields, OVERRIDE_FIELD: group}
        updated = replace(record, fields=fields, edited_in_erp=True)
        updated = replace(updated, normalized_search=_search_text(updated))
        updated = prepare_material(updated, previous=record.fields)
        uow.tech_operations.save(updated)
        _audit("references.covering_group_set", command.actor, command.now,
               {"record_id": str(record.id), "group": group}, uow)
        uow.commit()
    return updated


def coverings_catalog(uow: UnitOfWork, tab: TechOperationTab = TechOperationTab.COVERING) -> dict:
    from .coverings import build
    if tab not in MATERIAL_CATALOG_TABS:
        raise ReferenceValidationError("Таблица: термоусадка или оболочки")
    with uow:
        shelved = archived_record_reasons(uow)  # «В архив»: shown by its own list (`GET /tech-operations?include_archived`)
        records = [item for item in uow.tech_operations.list(tab=tab, query="", limit=100_000) if item.id not in shelved]
        columns = material_columns(tab, uow)
        own = [name for name in custom_columns(tab, uow) if name in columns]
        removed = sorted(removed_columns(tab, uow))
    result = build([(str(item.id), item.fields) for item in records],
                   groups={str(item.id): item.material_group or "other" for item in records})
    status = {str(item.id): item.classification_status for item in records}
    for row in result["rows"]:
        row["classification_status"] = status[row["id"]]
        row["material_group"] = row["group"]
    return {**result, "columns": columns, "custom_columns": own, "removed_columns": removed}


def _equipment_rows(uow: UnitOfWork) -> list[tuple[object, dict[str, str]]]:
    return [(item.id, item.fields) for item in uow.tech_operations.list(tab=EQUIPMENT_TABS, query="", limit=10_000)]


# --- БД.ОП: «Номер» is the operation code, the key that joins the row to its card template (БД.ТК) ---

OPERATION_CODE_KEY = "opNumber"
OPERATION_NAME_KEY = "opName"


def operation_code(fields: Mapping[str, str]) -> str:
    return str(fields.get(OPERATION_CODE_KEY) or "").strip()


def _operation_rows(uow: UnitOfWork) -> list[TechOperationRecord]:
    return list(uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000))


def _check_operation_grade(fields: Mapping[str, str]) -> None:
    """«Разряд» of a БД.ОП row (комплект ТД): empty or 1–6."""
    problem = operation_grade_problem(fields.get("opGrade"))
    if problem:
        raise ReferenceValidationError(problem)


def _check_operation_code(before: TechOperationRecord | None, fields: Mapping[str, str], uow: UnitOfWork) -> None:
    """«Номер» of a БД.ОП row is unique (letter case aside: «cut» next to «CUT» is a typo, not a second operation), and
    a row is not renamed away from a card template only it carries. Read under the transaction of the write."""
    new = operation_code(fields)
    old = operation_code(before.fields) if before is not None else ""
    if new == old:
        return
    archived = archived_operation_codes(uow)
    if new and archive_key(new) in archived:
        raise ReferenceValidationError(archived_code_message(new, archived[archive_key(new)]))
    if old and archive_key(old) in archived:
        raise ReferenceValidationError(
            f"Операция «{old}» в архиве: номер не меняется. Верните её из архива, затем правьте")
    _lock_identity(uow, TechOperationTab.OPERATION, new.casefold())  # a double «Сохранить» waits, then is refused
    others = [item for item in _operation_rows(uow) if before is None or item.id != before.id]
    if new and (same := next((item for item in others if operation_code(item.fields).casefold() == new.casefold()), None)):
        raise ExistingRecordError(f"Операция с номером «{operation_code(same.fields)}» уже есть — номер операции должен быть уникальным",
                                  existing_record(same, uow))
    templates: OperationTemplateCodes | None = getattr(uow, "operation_templates", None)
    if (old and templates is not None and old in templates.codes()
            and not any(operation_code(item.fields) == old for item in others)):
        raise ReferenceValidationError(
            f"Номер «{old}» не меняется: по нему к строке привязана карточка операции, она осталась бы без строки. "
            "Нужна другая операция — добавьте новую"
        )


def archived_operation_codes(uow: UnitOfWork) -> dict[str, str]:
    """Casefolded code → reason of every archived operation (`ReferenceKind.OPERATION_ARCHIVE`)."""
    references = getattr(uow, "references", None)
    return archived_operations(references.list()) if references is not None else {}


def archived_operation_facts(uow: UnitOfWork) -> dict[str, dict[str, str]]:
    """Casefolded code → {reason, by, at} of every archived operation: the reason is the entry's, who and when come from
    the journal event of the last «В архив» of that code (empty where the journal is not reachable)."""
    reasons = archived_operation_codes(uow)
    facts = {key: {"reason": reason, "by": "", "at": ""} for key, reason in reasons.items()}
    session = getattr(uow, "session", None)
    if not facts or session is None:
        return facts
    from sqlalchemy import select
    from app.shared.persistence import AuditEventRow
    by_aggregate = {archive_aggregate(key): key for key in facts}
    events = session.scalars(select(AuditEventRow).where(
        AuditEventRow.event_type == "references.operation_archived", AuditEventRow.aggregate_id.in_(list(by_aggregate)),
    ).order_by(AuditEventRow.occurred_at))
    for event in events:  # only the events of the codes archived now (one aggregate per code), oldest first: the last wins
        facts[by_aggregate[event.aggregate_id]].update(by=event.actor_name, at=event.occurred_at.isoformat())
    return facts


# --- «В архив» for a record of the bases (owner 21.12.2026 via L15: a mistaken record must not be lost or orphaned) ---

ARCHIVED_EDIT_REASON = "Запись в архиве — сначала верните её из архива, потом правьте"
ARCHIVE_REASON_MAX = 500  # the entry's value column holds 512


class RecordArchiveConflict(Exception):
    """The record is not in the state the person saw (409)."""


def archived_message(reason: str) -> str:
    """The end of a refusal that met an archived record of the same identity: where it is and what to do."""
    why = f" (причина: {reason})" if reason else ""
    return (f"уже есть в базе, но запись в архиве{why}. Включите «Архив» над таблицей и верните её из архива — "
            "вторую такую запись не создаю")


def archived_record_reasons(uow) -> dict[UUID, str]:
    """Record id → the reason of every archived record of the bases (`ReferenceKind.RECORD_ARCHIVE`)."""
    references = getattr(uow, "references", None)
    if references is None:
        return {}
    result: dict[UUID, str] = {}
    for key, reason in archived_records(references.list()).items():
        try:
            result[UUID(key)] = reason
        except ValueError:
            continue
    return result


def archive_of(uow) -> dict[UUID, str]:
    """`archived_record_reasons`, read once per unit of work (kept on its references repository, made anew on each
    `with uow`); `set_record_archived` refreshes it."""
    references = getattr(uow, "references", None)
    if references is None:
        return {}
    cached = getattr(references, "_record_archive", None)
    if cached is None:
        cached = archived_record_reasons(uow)
        try:
            references._record_archive = cached
        except AttributeError:
            pass
    return cached


def refuse_archived(record: TechOperationRecord, uow, *, fresh: bool = False) -> None:
    """An archived record is not changed until «Вернуть из архива». `fresh` — read its own entry now (after the record's
    `hold`, the state a concurrent «В архив» committed), not the unit of work's cached set."""
    if record.tab not in ARCHIVABLE_TABS:
        return
    own = getattr(getattr(uow, "references", None), "archived_reason", None)
    archived = own(record.id) is not None if fresh and own is not None else record.id in archive_of(uow)
    if archived:
        raise ReferenceValidationError(ARCHIVED_EDIT_REASON)


def records_of_key(record: TechOperationRecord, uow) -> list[TechOperationRecord]:
    """The other records of the record's family with the same identity (`_resolution_keys`), the archived ones among them:
    with any of them, archiving or returning the record changes what the ETK build resolves (`resolvable_records`) — the
    last active one of a key gives way to all the archived ones, a returned one takes their place."""
    keys = _resolution_keys(record)
    if not keys:
        return []
    return [other for other in uow.tech_operations.list(tab=tab_family(record.tab), query="", limit=100_000)
            if other.id != record.id and _resolution_keys(other) & keys]


def bring_up_to_date_plan(record: TechOperationRecord, uow, archived) -> tuple[FieldEdit, ...]:
    """«Вернуть из архива»: the cells the record takes from an active row of the same mark (a wire colour) or article (a
    БД.КОАКС connector × cable row) — an edit of the mark / the article writes them into the archived rows too, so
    normally there is nothing to take; rows that already differed (a legacy row, a load) differ still, and the rows of one
    mark / one article say the same (owner 19–20.10.2026: «у одного артикула не могут быть разные
    значения»). The window shows them (`/reissue`) before the return writes them; nothing written here."""
    if record.cable_kind == CableKind.WIRE.value:
        source = next((other for other in wire_siblings(record, uow) if other.id not in archived), None)
        own = WIRE_ROW_OWN
    elif record.tab == TechOperationTab.COAX and _coax_article(record.fields):
        source = next((other for other in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=100_000)
                       if other.id != record.id and other.id not in archived
                       and _coax_article(other.fields) == _coax_article(record.fields)), None)
        own = COAX_ROW_OWN
    else:
        source, own = None, frozenset()
    if source is None:
        return ()
    # The two rows may hold different columns (one came from the sheet, the other from the generator's form or a stock
    # lot): only the cells this row can take, a property under its sheet column or its schema key alike.
    given = sync_schema_fields(record.tab.value, source.fields) if record.tab == TechOperationTab.COAX else source.fields
    takes = {*record.fields, *stored_schema_keys(record.tab.value), *_row_own_columns(record, uow),
             *(_coax_card_columns() if record.tab == TechOperationTab.COAX else ())}
    own = own | {name for name in (*given, *takes) if is_pair_cell(record.tab, name)}
    shared = {name: value for name, value in given.items() if name not in own and name in takes
              and not (record.tab == TechOperationTab.COAX and is_coax_cable_column(name))}
    after = {**record.fields, **shared}
    if record.tab == TechOperationTab.COAX:
        for key, column in schema_columns(record.tab.value, record.fields).items():
            if key in shared and column not in shared and column not in own:
                after[column] = shared[key]
        after = sync_schema_fields(record.tab.value, after)
    return tuple(FieldEdit(name, record.fields.get(name, ""), value) for name, value in after.items()
                 if name not in own and record.fields.get(name, "") != value)


def _take_cells(record: TechOperationRecord, plan: Sequence[FieldEdit], uow) -> None:
    """Writes the plan as it was shown. The values are the active row's own, already in the base: they are copied, not
    checked again as typed ones (a value stored before a check existed must not keep a record in the archive forever)."""
    fields = {**record.fields, **{edit.field: edit.value for edit in plan}}
    updated = replace(record, fields=fields, edited_in_erp=True,
                      display_text=schema_display_text(record.tab.value, fields) or record.display_text)
    uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))


def archived_record_facts(uow) -> dict[UUID, dict[str, str]]:
    """Record id → {reason, by, at} of every archived record: the reason is the entry's, who and when come from the journal
    event of the last «В архив» of that record (one aggregate per record: its id)."""
    facts = {record_id: {"reason": reason, "by": "", "at": ""} for record_id, reason in archived_record_reasons(uow).items()}
    session = getattr(uow, "session", None)
    if not facts or session is None:
        return facts
    from sqlalchemy import select
    from app.shared.persistence import AuditEventRow
    events = session.scalars(select(AuditEventRow).where(
        AuditEventRow.event_type == "references.record_archived", AuditEventRow.aggregate_id.in_(list(facts)),
    ).order_by(AuditEventRow.occurred_at))
    for event in events:
        facts[event.aggregate_id].update(by=event.actor_name, at=event.occurred_at.isoformat())
    return facts


def _resolution_keys(record: TechOperationRecord) -> set[tuple[str, ...]]:
    if record.tab == TechOperationTab.WIRE:
        return {("wire", *wire_identity(record.fields, cable_mark(record)))}
    if record.tab in CABLE_TABS:
        return {("cable", cable_key(cable_mark(record)))} if cable_key(cable_mark(record)) else set()
    return {(family_root(record.tab).value, key) for key, _words in _identities(record.tab, record.fields)}


def resolvable_records(records: Sequence[TechOperationRecord], archived) -> list[TechOperationRecord]:
    """The records a reader that RESOLVES a text (the ETK build, the generator, «найти норму терминала») reads: all but the
    archived ones an active record shares an identity with (`_identities` / mark × colour), in their own order. So where
    an active one has the same article the active one wins; without one nothing moves — a reader that takes the first of
    two spellings takes the one it took before the archive. The lookup of a terminal is no such reader: of «43030-0001» /
    «430300001» under one key it takes the active one (`technology.find_terminal_records`), so it is told which are archived."""
    if not archived:
        return list(records)
    active = [record for record in records if record.id not in archived]
    taken = {key for record in active for key in _resolution_keys(record)}
    return [record for record in records if record.id not in archived or not (_resolution_keys(record) & taken)]


def live_first(records: Sequence[TechOperationRecord], archived) -> list[TechOperationRecord]:
    """`resolvable_records` for a reader that takes the FIRST row of an article (the generator form): the archived ones after
    all the live ones — a live terminal may have the article of an archived one as its BAG article."""
    return sorted(resolvable_records(records, archived), key=lambda record: record.id in archived)


@dataclass(frozen=True)
class RecordArchiveCommand:
    record_id: UUID
    reason: str
    actor: Actor
    now: datetime
    archive: bool  # True — «В архив» (the person saw it active), False — «Вернуть из архива» (saw it archived)
    # «Вернуть»: the cells the window showed as brought up to date (field, old, new); None — it showed none
    brought: tuple[tuple[str, str, str], ...] | None = None


def _listed(words: Iterable[str]) -> str:
    """«a», «b» и «c»: every one, each once."""
    *first, last = dict.fromkeys(words)
    return f"{', '.join(first)} и {last}" if first else last


def _cells_listed(row: TechOperationRecord, cells: Iterable[str]) -> str:
    """The cells as the record window of that row names them: by the column of the sheet it has, else by the card's own name."""
    twins = terminal_field_twins(row.fields)
    names = [f"«{shown_title(next(iter(twins.get(cell, ())[1:]), cell))}»" for cell in cells]
    return ("ячейки " if len(names) > 1 else "ячейку ") + _listed(names)


def part_switch_refusal(record: TechOperationRecord, archive: bool, uow: UnitOfWork) -> str:
    """The words of `part_switch`."""
    return part_switch(record, archive, uow)[0]


def part_switch(record: TechOperationRecord, archive: bool, uow: UnitOfWork) -> tuple[str, TechOperationRecord | None]:
    """Why «В архив» (`archive`) or «Вернуть из архива» of a terminal, a lug is refused: a line of the reason, a line of what to do; "" — it is not. The archive
    never hands a part from one row to another in silence (coordinator 24.12.2026). «Вернуть» — not beside a live row of the part: two live ones there cannot
    be. «В архив» — not while an archived row has a part of this one: the cards that write the shared article would take the norm of that row, and nothing asks
    for a check of the issued ones. An edit does ask, so the article leaves the live row first — then both ways are open.
    What to clear is asked of the live row as it is now (`part_cells`): every cell the shared articles stand in, all at once — with these empty the command passes.
    «Термоусадка» and «Оболочки»: «Вернуть» — not beside a live record of the same name or article and maker (`_material_twin`); «В архив» is never refused.
    → (the words, the other row — the first one named)."""
    if record.tab in MATERIAL_CATALOG_TABS:
        return ("", None) if archive else _material_twin(record, uow)
    shared = uow.tech_operations.part_twins(record, live=not archive) if record.tab in TERMINAL_TABS else {}
    others = [(other, keys) for record_id, keys in shared.items() if (other := uow.tech_operations.get(record_id)) and part_cells(other.fields, keys)]
    if not others:
        return "", None
    others.sort(key=lambda item: "terArticle" not in part_cells(record.fields, item[1]))  # the row of the REEL article first
    own = part_cells(record.fields, {key for _other, keys in others for key in keys})
    live = [(record, own)] if archive else [(other, part_cells(other.fields, keys)) for other, keys in others]
    name = lambda row: f"«{row_article(row.fields)}»"  # noqa: E731
    places = _listed(name(other) + (f" в таблице «{TERMINAL_TITLES[other.tab.value]}»" if other.tab != record.tab else "") for other, _keys in others)
    written = {f"«{article}»" for _row, cells in live for article in cells.values()}
    articles, one, single = _listed(f"«{article}»" for _row, cells in live for article in cells.values()), len(others) == 1, len(written) == 1
    if archive:
        words = (f"В архив нельзя: {'у строки' if one else 'у строк'} в архиве {places} {'тот же артикул' if single else 'те же артикулы'} {articles} — карты с "
                f"{'ним' if single else 'ними'} молча взяли бы норму из {'неё' if one else 'них'}.\n"
                f"Сначала очистите {_cells_listed(record, own)} этой строки: карты с {articles} возьмут норму {'строки' if one else 'строк'} из архива, проверка выданных ЭТК "
                f"запросится. Нужна {'та строка' if one else 'одна из тех строк'} — после этого верните её из архива.")
        return words, others[0][0]
    clear = _listed(f"{'в той строке' if one else f'в строке {name(row)}'} {_cells_listed(row, cells)}" for row, cells in live)
    return (f"Вернуть нельзя: {_listed(f'«{article}»' for article in own.values())} — {'та же деталь' if len(set(own.values())) == 1 else 'те же детали'}, что у "
            f"{'действующей строки' if one else 'действующих строк'} {places}, а двух действующих строк у одной детали не бывает.\n"
            f"Сначала очистите {clear}: карты с {articles} возьмут норму из этой записи, проверка выданных ЭТК запросится."), others[0][0]


def _material_twin(record: TechOperationRecord, uow: UnitOfWork) -> tuple[str, TechOperationRecord | None]:
    """Why a heat-shrink or a covering does not come back: its name or article (with the maker) is a live record's by now."""
    own, archived = dict(_identities(record.tab, record.fields)), archived_record_reasons(uow)
    for other in uow.tech_operations.list(tab=tab_family(record.tab), query="", limit=100_000):
        same = next((key for key, _words in _identities(other.tab, other.fields) if key in own), None)
        if same is not None and other.id != record.id and other.id not in archived:
            return (f"Вернуть нельзя: {own[same][0].lower()}{own[same][1:]} уже есть в базе действующей записью.\n"
                    "Откройте её: нужна эта запись — сначала перенесите в архив ту или исправьте у неё наименование и артикул."), other
    return "", None


def _refuse_part_switch(record: TechOperationRecord, archive: bool, uow: UnitOfWork) -> None:
    if not archive:  # two returns of one part at once: the second one sees the row of the first
        names = {key for key, _words in _identities(record.tab, record.fields)} if record.tab in MATERIAL_CATALOG_TABS else set()
        uow.tech_operations.lock_identities(family_root(record.tab).value, sorted(names | _part_locks(record.tab, record.fields)))
    refusal, other = part_switch(record, archive, uow)
    if other is not None:
        raise ExistingRecordError(refusal, existing_record(other, uow))


def set_record_archived(command: RecordArchiveCommand, uow: UnitOfWork) -> dict[str, object]:
    """«В архив» / «Вернуть из архива» of a record of `ARCHIVABLE_TABS`. Nothing of the record changes: its cells, its id
    and every text that names it stay; only the archive entry is added or removed, with a journal event (who, when, the
    required reason). The archive is not a gate on the record's use — whatever already names it keeps resolving it.
    The state the person saw is the command's version: archived meanwhile / returned meanwhile — 409, nothing written."""
    reason = " ".join(str(command.reason or "").split())
    if not reason:
        raise ReferenceValidationError("Укажите причину" + (" — почему запись уходит в архив" if command.archive
                                                             else " — почему запись возвращается из архива"))
    if len(reason) > ARCHIVE_REASON_MAX:
        raise ReferenceValidationError(f"Причина длиннее {ARCHIVE_REASON_MAX} знаков")
    with uow:
        open_tables(uow)
        record = uow.tech_operations.get(command.record_id)
        if record is None:
            raise LookupError("Запись справочника не найдена")
        if record.tab not in ARCHIVABLE_TABS:
            raise ReferenceValidationError("Записи этой таблицы в архив не переносят")
        # A concurrent edit, move, load or stock binding of this record waits, or is waited for; the whole mark / article,
        # because a return copies the cells of another row of it.
        hold_group(record, uow)
        record = held_record(record.id, uow)
        key = str(record.id).lower()
        current = archived_records(uow.references.list())
        if command.archive and key in current:
            raise RecordArchiveConflict("Запись уже в архиве — список устарел, обновите его")
        if not command.archive and key not in current:
            raise RecordArchiveConflict("Записи уже нет в архиве — список устарел, обновите его")
        others = {UUID(item) for item in current if item != key}
        # With another record of the key — active or archived — the ETK build resolves it differently after this
        # (`resolvable_records`): the refresh is queued. Without one nothing a card reads changes — no request, no revision.
        same_key = records_of_key(record, uow)
        twins = [item for item in same_key if item.id not in others]
        # «Термоусадка», «Оболочки»: a stored card reads what it read when it was built, whatever is in the archive
        # (`techcard_build.enrich_shrink_temperatures`) — no request, no revision, with a twin or without.
        reread = bool(same_key) and record.tab not in MATERIAL_CATALOG_TABS
        brought: list[str] = []
        if record.tab in (*TERMINAL_TABS, *MATERIAL_CATALOG_TABS):
            _refuse_part_switch(record, command.archive, uow)
        plan = () if command.archive else bring_up_to_date_plan(record, uow, others)
        if not command.archive and set(command.brought or ()) != {(edit.field, edit.old, edit.value) for edit in plan}:
            # exactly what the person was shown, both ways: the active row changed since, or went to the archive itself
            names = list(dict.fromkeys(shown_title(edit.field) for edit in plan))
            raise RecordArchiveConflict(
                ("Возврат перепишет общие ячейки записи по действующей строке: " + ", ".join(names[:5])
                 + (f" и ещё {len(names) - 5}" if len(names) > 5 else "") if names
                 else "Действующей строки с общими ячейками больше нет — запись вернётся со своими значениями")
                + ". Окно показывало другое — закройте его и откройте заново")
        if command.archive:
            uow.references.add(ReferenceEntry(uuid4(), ReferenceKind.RECORD_ARCHIVE, key, key, reason, len(current)),
                               refresh=reread)
        else:
            uow.references.discard(ReferenceKind.RECORD_ARCHIVE, key, refresh=reread)
            if plan:
                _take_cells(record, plan, uow)
                brought = [edit.field for edit in plan]
        references = getattr(uow, "references", None)
        if references is not None and hasattr(references, "_record_archive"):
            references._record_archive = None
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=record.id,
            event_type="references.record_archived" if command.archive else "references.record_restored",
            actor=command.actor, occurred_at=command.now,
            details={"record_id": key, "tab": record.tab.value, "display_text": record.display_text, "reason": reason,
                     **({"brought_up_to_date": brought} if brought else {}),
                     **({"active_twins": [item.display_text for item in twins[:10]]} if twins else {})},
        ))
        uow.commit()
    return {"id": key, "tab": record.tab.value, "archived": command.archive, "reason": reason, "brought_up_to_date": brought}


def archived_code_message(code: str, reason: str = "") -> str:
    """The refusal of a new row / card under the code of an archived operation: where the old one is and what to do."""
    why = f" (причина: {reason})" if reason else ""
    return (f"Операция «{code}» уже есть, но она в архиве{why}. Включите «Показать архив» в БД.ОП или в шаблонах техкарт "
            "и верните её из архива — заново заводить её не нужно")


def create_operation_row_in(code: str, name: str, copy_of: str, uow: UnitOfWork) -> TechOperationRecord:
    """A new БД.ОП row inside an open unit of work (nothing committed): «Номер» = `code`, «Название» = `name`. A copy
    takes every other cell of the first row of `copy_of` (the time norms among them); otherwise the row gets the
    columns of the existing rows, empty. The code's uniqueness is checked by `_create_in` under the same transaction."""
    rows = _operation_rows(uow)
    source = next((item for item in rows if copy_of and operation_code(item.fields) == copy_of), None)
    if source is not None:
        fields = dict(source.fields)
    else:
        fields = {key: "" for key in (rows[0].fields if rows else {})}
    fields.update({OPERATION_CODE_KEY: code, OPERATION_NAME_KEY: name})
    columns = schema_columns(TechOperationTab.OPERATION.value, fields)
    for key, value in ((OPERATION_CODE_KEY, code), (OPERATION_NAME_KEY, name)):
        if key in columns:
            fields[columns[key]] = value
    # a copy's norms come from its source: only what differs from it is checked, not a legacy value nobody typed here
    return _create_in(TechOperationTab.OPERATION, _clean_new_fields(TechOperationTab.OPERATION, fields), uow,
                      checked_against=source.fields if source is not None else None)


def _clean_new_fields(tab: TechOperationTab, values: dict[str, str]) -> dict[str, str]:
    if tab not in EDITABLE_TABS:
        raise ReferenceValidationError("База только для просмотра")
    return {str(key).strip(): _clean_cell(value) for key, value in values.items() if str(key).strip()}


def _create_in(tab: TechOperationTab, fields: dict[str, str], uow: UnitOfWork,
               cable_kind: CableKind | None = None, ter_kind: str | None = None, *,
               checked_against: Mapping[str, str] | None = None) -> TechOperationRecord:
    """A new record inside an open unit of work (nothing committed); `fields` cleaned by `_clean_new_fields`. The record
    goes to `tab` (`cable_kind` / `ter_kind` — the list API before migration 0165 — name another base of its family);
    a cable base's row takes the columns of that base. `checked_against` — the record a copy is made of: its numbers
    the copy keeps unchanged are not checked again (`_check_numbers`)."""
    tab = family_member(tab, cable_kind, ter_kind)
    if tab in EQUIPMENT_TABS:
        if not (fields.get("Тип") or fields.get("obType")):
            fields = {**fields, "Тип": CATALOG_TYPES[tab.value]}
        tab = equipment_tab(fields)
        # Number, row and code are checked and given under this same transaction as the save.
        fields = prepare_equipment(fields, _equipment_rows(uow), creating=True)
    if tab == TechOperationTab.COAX and any(is_coax_cable_column(key) and value for key, value in fields.items()):
        raise ReferenceValidationError(COAX_CABLE_DIAMETERS_REASON)
    filled = [value for value in fields.values() if value]
    if not filled:
        raise ReferenceValidationError("Заполни хотя бы одно поле")
    if tab in CABLE_TABS:
        kind = CableKind(CABLE_KIND_BY_TAB[tab])
        _check_cable_mark(tab, fields)
        fields = _wire_fields(kind, fields, uow, pad_own=True)
        if kind == CableKind.WIRE:
            _lock_identity(uow, tab, cable_twin_key(fields.get(MARK_FIELD)))
            _check_wire_row(fields, uow)
    else:
        # the owner's columns given empty — not those removed from the table (БД.КОАКС «Дата цены», 25.10.2026)
        pad = [name for name in custom_columns(tab, uow) if name not in _dropped_columns(tab)]
        fields = _without_empty_cable_columns(tab, {**{name: "" for name in pad}, **sync_schema_fields(tab.value, fields)})
    _check_terminal_card(tab, fields)
    _check_terminal_identity(tab, fields)
    fields = _check_numbers(tab, checked_against or {}, fields)
    _check_core_colors(CABLE_KIND_BY_TAB[tab] if tab in CABLE_TABS else None, fields)
    if tab == TechOperationTab.COAX and getattr(uow.tech_operations, "locks", False):
        # an archived row of the article may follow the new one (`_archived_follow_load`): the article's rows first, then
        # the lock of the new row's identity — the order an edit and a load take them (a load holds them already)
        key = ("coax", _coax_article(fields))
        if key[1] and key not in (getattr(uow.tech_operations, "load_groups", None) or {}):
            hold_records(uow, [other.id for other in uow.tech_operations.list(tab=tab, query="", limit=100_000)
                               if _group_key(other) == key])
    _check_unique(tab, fields, uow)
    if tab == TechOperationTab.OPERATION:
        _check_operation_code(None, fields, uow)
        _check_operation_grade(fields)
    display = schema_display_text(tab.value, fields) or filled[0]
    record = TechOperationRecord.create(
        tab=tab, display_text=display, search_text="", source_sheet="", sort_key=display, fields=fields,
        edited_in_erp=True,
    )
    uow.tech_operations.save(record)
    _join_group(record, uow)
    return uow.tech_operations.get(record.id) or record


def _kind_rule(uow: UnitOfWork, diameters: Sequence[TechOperationRecord] | None = None):
    """(fields, mark) → the cable list of a БД.ПРОВ row being created (`cables.resolve_kind`), over the D-table
    `diameters` (None — the stored one) and the manual moves, read once in the open unit of work."""
    if diameters is None:
        diameters = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=100_000)
    dia_keys = frozenset(diameter_index(diameters))
    references = getattr(uow, "references", None)
    overrides = cable_overrides(references.list()) if references is not None else {}
    return lambda fields, mark: resolve_kind(fields, mark, dia_keys, overrides)


def _wire_fields(kind: CableKind, fields: Mapping[str, str], uow: UnitOfWork, *, pad_own: bool = False,
                 pad_all: bool = False) -> dict[str, str]:
    """A БД.ПРОВ row's fields shaped to its list (`domain.cable_fields`): its columns are the list's and the owner's
    columns of the list. `pad_own` — the row gets the owner's columns of the list it lacks (empty), as a new record
    always did; `pad_all` — every column of the list (a loaded row, editable on screen in every cell).
    An ETHERNET row always gets every column of its list (its supply and material columns are the list's, not the
    owner's, so a row created or moved here is editable in each) and its empty «Категория», «Экран», «Число пар»,
    «Прокладка» read from the type, the mark and «Число жил» (`cables.lan_fill`)."""
    sheet = CABLE_COLUMNS[kind.value]
    own = tuple(cable_list_own(kind.value, custom_columns(cable_tab(kind), uow)))
    if kind == CableKind.LAN:
        pad_all = True
        fields = lan_fill(fields, str(fields.get(MARK_FIELD) or ""))
    pad = (*sheet, *own) if pad_all else own if pad_own else ()
    return cable_fields((*sheet, *own), fields, pad)


def create_record(command: CreateRecordCommand, uow: UnitOfWork) -> TechOperationRecord:
    """A new record and what its form gives along — the structure of a монтажный wire, D1–D3 of a coax cable — in one
    transaction (REFA-04): any refusal leaves nothing behind (no record, structure or D row), so a retry is not refused
    as «уже есть»."""
    fields = _clean_new_fields(command.tab, command.fields)
    with uow:
        if command.hookup is not None and getattr(uow.tech_operations, "locks", False):
            # the structure is written into every colour of the mark: their rows first, then the lock of the new row's
            # identity — the order an edit and a load take them
            key = ("wire", cable_key(fields.get(MARK_FIELD)))
            hold_records(uow, [other.id for other in uow.tech_operations.list(tab=TechOperationTab.WIRE, query="", limit=100_000)
                               if _group_key(other) == key])
        record = _create_in(command.tab, fields, uow, command.cable_kind, command.ter_kind)
        _check_material_group(record.tab, record.fields)  # the tab the row was routed to (a shrink tube leaves «mat»)
        _archived_follow_load(None, record, archived_record_reasons(uow), command.now, uow)
        _audit("references.tech_record_created", command.actor, command.now, {
            "record_id": str(record.id), "tab": record.tab.value,
        }, uow)
        if (hookup := command.hookup) is not None:
            if record.tab != TechOperationTab.WIRE:
                raise ReferenceValidationError("Строение задаётся только монтажному проводу")
            _wire, record = save_hookup_in(SaveHookupCommand(
                record_id=record.id, series=hookup.series, gauge_id=hookup.gauge_id, insulation=hookup.insulation,
                outer_d_mm=hookup.outer_d_mm, voltage_v=hookup.voltage_v, temp_min_c=hookup.temp_min_c,
                temp_max_c=hookup.temp_max_c, old=hookup.old, actor=command.actor, now=command.now,
                conductor_material=hookup.conductor_material, insulation_thickness_mm=hookup.insulation_thickness_mm,
            ), uow)
        if (diameters := command.diameters) is not None:
            if record.tab != TechOperationTab.CAB_COAX:
                raise ReferenceValidationError("D1–D3 задаются только коаксиальному кабелю")
            set_coax_diameters_in(SetCoaxDiametersCommand(
                cable=cable_mark(record), dia_id=diameters.dia_id, old=diameters.old, value=diameters.value,
                actor=command.actor, now=command.now,
            ), uow)
        uow.commit()
    return record


@dataclass(frozen=True)
class MoveRecordCommand:
    record_id: UUID
    tab: TechOperationTab  # another base of the record's family
    actor: Actor
    now: datetime


MOVE_FAMILY_REASON = ("Строку переносят только в соседнюю базу того же листа: «Терминалы» ↔ «Наконечники» или между "
                      "базами кабелей")


def move_record(command: MoveRecordCommand, uow: UnitOfWork) -> TechOperationRecord:
    """Moves a row to another base of its sheet family by hand (the rule misjudged it): «Терминалы» ↔ «Наконечники»,
    or between the cable bases. The row keeps its id, so its stock links and the readers that hold the id follow it.

    «Терминалы» / «Наконечники»: the fields stay as they are; the row is marked edited in ERP, so a mirror reload keeps
    the move (it knows the row by its family and mirror key). A cable: the row takes the columns of the new base —
    every filled value stays, an empty cell of a column the new base has not leaves (`domain.cable_fields`); a
    монтажный wire's other colours move with it (the base is the mark's). The move is kept by the mark in the
    `cable_kind` map, so the row recreated by a mirror reload (its cells still follow the mirror) or a row of that mark
    created anew lands in the same base; moving it back to the base the rule gives removes the entry."""
    with uow:
        moved, changed = _move_in(command, uow)
        if changed:
            uow.commit()
    return moved


def _move_in(command: MoveRecordCommand, uow: UnitOfWork) -> tuple[TechOperationRecord, bool]:
    """`move_record` inside an open unit of work (nothing committed): the record after, and whether it moved."""
    record = _editable(command.record_id, uow)
    family = tab_family(record.tab)
    if len(family) < 2 or command.tab not in family:
        raise ReferenceValidationError(MOVE_FAMILY_REASON)
    details: dict[str, object] = {}
    if record.tab != command.tab and record.tab in CABLE_TABS:
        details = _move_cable(record, CableKind(CABLE_KIND_BY_TAB[command.tab]), uow)
    elif record.tab != command.tab:
        uow.tech_operations.save(replace(record, tab=command.tab, edited_in_erp=True))
        details = {"rule": ter_tab(ter_kind_of(record.fields)).value}
    if record.tab != command.tab:
        _audit("references.record_moved", command.actor, command.now, {
            "record_id": str(record.id), "title": record.display_text, "from": record.tab.value,
            "to": command.tab.value, **details}, uow)
    return uow.tech_operations.get(record.id), record.tab != command.tab


def _move_cable(record: TechOperationRecord, kind: CableKind, uow: UnitOfWork) -> dict[str, object]:
    mark = cable_mark(record)
    key = normalized_cable_key(mark)
    if kind == CableKind.WIRE:  # it becomes a монтажный wire: one row per mark × colour, as for a new one
        _lock_identity(uow, TechOperationTab.WIRE, cable_twin_key(mark))
        _check_moved_wire(_wire_fields(kind, {**record.fields, MARK_FIELD: mark}, uow), uow, record.id)
    diameters = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10_000)
    auto, _reason = auto_kind(record.fields, mark, frozenset(diameter_index(diameters)))
    entries = [entry for entry in uow.references.list()
               if not (entry.kind == ReferenceKind.CABLE_KIND and entry.normalized_key == key)]
    if kind != auto:
        position = max((entry.position for entry in entries if entry.kind == ReferenceKind.CABLE_KIND), default=-1) + 1
        entries.append(ReferenceEntry.create(ReferenceKind.CABLE_KIND, mark, kind.value, position))
    uow.references.replace(tuple(entries))
    colours = wire_siblings(record, uow)  # the base is the mark's: its other colours move with it
    for item in (record, *colours):
        moved = replace(item, tab=cable_tab(kind), fields=_wire_fields(kind, item.fields, uow))
        uow.tech_operations.save(replace(moved, normalized_search=_search_text(moved)))
    return {"mark": mark, "manual": kind != auto, **({"colour_rows": len(colours)} if colours else {})}


# --- «Склад → база данных»: a stock article tied to, or made into, a record; each event is journaled (T14) ---

@dataclass(frozen=True)
class LinkStockCommand:
    """`record_id` — an existing record (with `edits` — its fields change from the article; without — only tied);
    no `record_id` — a new record in `tab` from `fields`."""
    article: StockArticle
    actor: Actor
    now: datetime
    record_id: UUID | None = None
    tab: TechOperationTab | None = None
    fields: dict[str, str] | None = None
    edits: tuple[FieldEdit, ...] = ()


@dataclass(frozen=True)
class StockLinkResult:
    record: TechOperationRecord
    entry: StockLinkEntry | None  # None: the article was already tied to this record and nothing changed — no new row


def _journal(event: StockLinkEvent, command: LinkStockCommand, record: TechOperationRecord,
             changes: tuple[StockLinkChange, ...], uow: UnitOfWork) -> StockLinkEntry:
    entry = StockLinkEntry(
        id=uuid4(), occurred_at=command.now, event=event, article=command.article, record_id=record.id,
        record_tab=record.tab, record_text=record.display_text, changes=changes,
        actor_id=command.actor.id, actor_name=command.actor.name,
    )
    uow.stock_links.add(entry)
    return entry


def _changes(before: dict[str, str], after: dict[str, str], named: set[str]) -> tuple[StockLinkChange, ...]:
    """What changed, as the person named it: the fields they gave; the schema values derived from them (БД.ТЕР
    «Product Name» → terComponent) only when none of theirs changed — the row reads once, not twice."""
    changed = [key for key, value in after.items() if before.get(key, "") != value]
    own = [key for key in changed if key in named] or changed
    return tuple(StockLinkChange(key, before.get(key, ""), after[key]) for key in own)


def link_stock_article(command: LinkStockCommand, uow: UnitOfWork) -> StockLinkResult:
    """One event of «склад → база данных», written with the record change in one transaction: the record and its
    journal row are saved together or not at all. Tying the same article to the same record again writes nothing."""
    article = {"lot_id": str(command.article.lot_id), "grn": command.article.grn, "source": "warehouse"}
    if command.record_id is None:
        if command.tab is None:
            raise ReferenceValidationError("Укажите базу новой записи")
        fields = _clean_new_fields(command.tab, command.fields or {})
        if (command.tab == TechOperationTab.TERMINAL and command.article.article.strip() and not any(
                value and ("terArticle" in key or "ртикул" in key and "контакта" in key) for key, value in fields.items())):
            # The stock article IS the contact's article: a terminal made from a lot carries it («Терминал без артикула» is refused).
            fields["Артикул контакта (REEL)"] = command.article.article.strip()
        with uow:
            record = _create_in(command.tab, fields, uow)
            _archived_follow_load(None, record, archived_record_reasons(uow), command.now, uow)
            changes = _changes({}, record.fields, set(fields))
            entry = _journal(StockLinkEvent.CREATED, command, record, changes, uow)
            _audit("references.tech_record_created", command.actor, command.now,
                   {"record_id": str(record.id), "tab": record.tab.value, **article}, uow)
            uow.commit()
        return StockLinkResult(record, entry)
    if command.edits:
        _check_edit_count(command.edits)
    with uow:
        record = _editable(command.record_id, uow, alone=not command.edits, edits=command.edits)
        if command.tab is not None and record.tab != command.tab and not (
                command.tab == TechOperationTab.MATERIAL and record.tab in MATERIAL_TABS):
            raise ReferenceValidationError("Запись из другой базы")
        changes: tuple[StockLinkChange, ...] = ()
        if command.edits:
            before, record = _edit_in(command.record_id, command.edits, command.now, uow)
            _same_article(record, command.edits, command.now, uow)
            changes = _changes(before.fields, record.fields, {edit.field for edit in command.edits})
        if changes:
            entry = _journal(StockLinkEvent.UPDATED, command, record, changes, uow)
            _audit("references.tech_record_edited", command.actor, command.now, {
                "record_id": str(record.id), "tab": record.tab.value, "fields": [change.field for change in changes],
                **article}, uow)
        elif uow.stock_links.list(record_id=record.id, lot_id=command.article.lot_id, limit=1):
            return StockLinkResult(record, None)
        else:
            entry = _journal(StockLinkEvent.LINKED, command, record, (), uow)
        uow.commit()
    return StockLinkResult(record, entry)


def stock_links(uow: UnitOfWork, *, record_id: UUID | None = None, limit: int = 500) -> list[StockLinkEntry]:
    """The journal, newest first: of one record, or all of it."""
    with uow:
        return uow.stock_links.list(record_id=record_id, limit=limit)


def duplicate_equipment(record_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> TechOperationRecord:
    """«Ещё такой же»: the unit's fields copied, the next instance number («ОБ.070.8» → «ОБ.070.9»), a new row number.
    The source and every other record keep their numbers; the tool code stays with the original."""
    with uow:
        open_tables(uow)
        source = uow.tech_operations.get(record_id)
        if source is None:
            raise LookupError("Запись справочника не найдена")
        if source.tab not in EQUIPMENT_TABS:
            raise ReferenceValidationError("Копировать можно только оборудование")
        rows = _equipment_rows(uow)
        fields = {key: value for key, value in source.fields.items() if key not in (CODE_KEY, ROW_KEY)}
        fields[INV_KEY] = next_instance_inventory(field(source.fields, INV_KEY), [item[1] for item in rows])
        fields = prepare_equipment(fields, rows, creating=True)
        fields = sync_schema_fields(source.tab.value, fields)
        display = schema_display_text(source.tab.value, fields) or source.display_text
        record = TechOperationRecord.create(
            tab=source.tab, display_text=display, search_text="", source_sheet="",
            sort_key=display, fields=fields, edited_in_erp=True,
        )
        record = replace(record, equipment_model_id=source.equipment_model_id)  # another unit of the same model
        uow.tech_operations.save(record)
        _audit("references.tech_record_created", actor, now, {
            "record_id": str(record.id), "tab": record.tab.value, "copy_of": str(source.id),
        }, uow)
        uow.commit()
    return record


# --- Equipment identity (owner 05.11.2026: links by id; `equipment_identity.py`) ---

def equipment_models(uow: UnitOfWork) -> list[dict]:
    with uow:
        return uow.equipment.models()


def equipment_links_report(uow: UnitOfWork) -> dict:
    with uow:
        return uow.equipment.report()


def set_equipment_serves(unit_id: UUID, target_ids: Sequence[UUID], actor: Actor, now: datetime, uow: UnitOfWork) -> list[str]:
    """«Обслуживает» of a supporting unit (compressor, chiller…): the whole list of units it serves."""
    with uow:
        result = uow.equipment.set_serves(unit_id, target_ids)
        _audit("references.equipment_serves_set", actor, now, {"record_id": str(unit_id), "serves": result}, uow)
        uow.commit()
    return result


def set_equipment_role(model_id: UUID, role: str, actor: Actor, now: datetime, uow: UnitOfWork) -> dict:
    """«Операционное» / «обеспечивающее» of a model, confirmed by the owner."""
    with uow:
        result = uow.equipment.set_role(model_id, role)
        _audit("references.equipment_role_set", actor, now, {"model_id": str(model_id), "role": role}, uow)
        uow.commit()
    return result


def equipment_screen_groups() -> list[dict]:
    """«Группа на экране» (owner 21.11.2026): the groups of «Производство → Оборудование» in the screen's order."""
    return [{"code": code, "label": label} for code, label in SCREEN_GROUPS.items()]


def set_equipment_screen_group(model_id: UUID, group: str | None, actor: Actor, now: datetime, uow: UnitOfWork) -> dict:
    """«Группа на экране» of a model (None — the keyword rule decides); every change is journaled."""
    if group is not None and group not in SCREEN_GROUPS:
        raise ReferenceValidationError(f"«Группа на экране»: одна из {', '.join(SCREEN_GROUPS.values())}")
    with uow:
        result, changed = uow.equipment.set_screen_group(model_id, group)
        if changed:
            _audit("references.equipment_screen_group_set", actor, now, {
                "model_id": str(model_id), "inventory_numbers": result["inventory_numbers"],
                "screen_group": group, "label": SCREEN_GROUPS.get(group or "", "авто")}, uow)
            uow.commit()
    return result


def set_equipment_model(unit_id: UUID, model_id: UUID | None, actor: Actor, now: datetime, uow: UnitOfWork) -> str:
    """Moves a unit to another model (None — a model of its own): the operations stay linked to the models."""
    with uow:
        result = uow.equipment.set_unit_model(unit_id, model_id)
        _audit("references.equipment_model_set", actor, now, {"record_id": str(unit_id), "model_id": result}, uow)
        uow.commit()
    return result


def equipment_shown_ids(uow: UnitOfWork) -> list[str]:
    """Machines with the checkbox «Показывать в «Оборудовании»» (owner 19.11.2026, migration 0206)."""
    with uow:
        return uow.equipment.shown_ids()


def set_equipment_shown(unit_id: UUID, shown: bool, actor: Actor, now: datetime, uow: UnitOfWork) -> bool:
    """Puts a БД.ОБ machine on «Производство → Оборудование» or takes it off; every change is journaled."""
    with uow:
        inventory, changed = uow.equipment.set_shown(unit_id, shown)
        if changed:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=unit_id, event_type="references.equipment_shown", actor=actor, occurred_at=now,
                details={"inventory": inventory, "shown": "да" if shown else "нет"}))
            uow.commit()
    return shown


# «Кто налаживает» of a БД.ОБ machine (owner 20.11.2026; migration 0213 holds the CHECK): value → Russian label.
SETUP_BY_LABELS = {"operator": "Сам оператор", "technician": "Наладчик"}


def equipment_technician_ids(uow: UnitOfWork) -> list[str]:
    """Machines whose «Кто налаживает» is «Наладчик» (owner 20.11.2026, migration 0213); the rest — «Сам оператор»."""
    with uow:
        return uow.equipment.technician_ids()


def set_equipment_setup_by(unit_id: UUID, setup_by: str, actor: Actor, now: datetime, uow: UnitOfWork) -> str:
    """«Кто налаживает» of a БД.ОБ machine: «Сам оператор» or «Наладчик»; every change is journaled."""
    if setup_by not in SETUP_BY_LABELS:
        raise ReferenceValidationError(f"«Кто налаживает»: «Сам оператор» или «Наладчик», а не «{setup_by}»")
    with uow:
        inventory, changed = uow.equipment.set_setup_by(unit_id, setup_by)
        if changed:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=unit_id, event_type="references.equipment_setup_by", actor=actor, occurred_at=now,
                details={"inventory": inventory, "setup_by": SETUP_BY_LABELS[setup_by]}))
            uow.commit()
    return setup_by


# --- «Кабели и провода»: the three lists, moving a БД.ПРОВ row between them, D1·D2·D3 of a coax cable ---

def cable_overrides(entries: Sequence[ReferenceEntry]) -> dict[str, CableKind]:
    """Mark key → the list a row of that mark was moved to by hand. A move to the closed «Прочие кабели» («other»,
    before 20.10.2026) is no move: the rule decides."""
    return {entry.normalized_key: CableKind(entry.value) for entry in entries
            if entry.kind == ReferenceKind.CABLE_KIND and entry.value in CABLE_KIND_VALUES}


def list_cables(uow: UnitOfWork) -> list[CableRow]:
    """Every БД.ПРОВ row with its list, the D-table cables without a БД.ПРОВ row and the coax cards without either,
    sorted by the cable key so a family («RG58», «RG-58 A/U», «RG-58 C/U») stands together."""
    return cable_catalog(uow).rows


@dataclass(frozen=True)
class CableCatalog:
    rows: list[CableRow]
    gauges: list[WireGauge]
    hookups: dict[str, HookupWire]  # by mark key
    usage: dict[UUID, int]  # gauge id → hook-up wires on it
    columns: list[str] = dc_field(default_factory=list)  # the owner's own БД.ПРОВ columns of every list, each once
    connectors: dict[str, list[TechOperationRecord]] = dc_field(default_factory=dict)  # cable key → БД.КОАКС rows
    # cable list → its columns: the list's own (`CABLE_COLUMNS`), then the owner's columns of that list; neither has
    # the columns removed 25.10.2026 (`removed_by_kind` — shown and edited in the row's card only)
    columns_by_kind: dict[str, list[str]] = dc_field(default_factory=dict)
    custom_by_kind: dict[str, list[str]] = dc_field(default_factory=dict)  # cable list → the owner's columns of it
    removed_by_kind: dict[str, list[str]] = dc_field(default_factory=dict)  # cable list → its removed columns


def cable_catalog(uow: UnitOfWork) -> CableCatalog:
    with uow:
        wires = uow.tech_operations.list(tab=CABLE_TABS, query="", limit=40_000)
        diameters = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10_000)
        cards = {card.name_key: card for card in uow.cable_structure.cards()}
        gauges = uow.cable_structure.gauges()
        hookups = {wire.mark_key: wire for wire in uow.cable_structure.hookups()}
        usage = uow.cable_structure.gauge_usage()
        custom_by_kind = {kind: cable_list_own(kind, custom_columns(cable_tab(kind), uow)) for kind in CABLE_KIND_VALUES}
        kept = {name for names in custom_by_kind.values() for name in names}
        own_columns = [name for name in cable_custom_columns(uow) if name in kept]
        connectors = connectors_by_cable(uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000))
    rows = sorted(cable_rows(wires, diameters, cards), key=lambda row: (row.key, row.cable))
    columns_by_kind = {kind: [*CABLE_COLUMNS[kind], *(name for name in own if name not in CABLE_COLUMNS[kind])]
                       for kind, own in custom_by_kind.items()}
    removed_by_kind = {kind: [name for name in CABLE_WRITABLE[kind] if name in CABLE_DROPPED[kind]]
                       for kind in CABLE_KIND_VALUES}
    return CableCatalog(rows, gauges, hookups, usage, own_columns, connectors, columns_by_kind, custom_by_kind,
                        removed_by_kind)


# --- «Сечения AWG ↔ мм²» ---

@dataclass(frozen=True)
class SaveGaugeCommand:
    gauge_id: UUID | None  # None — a new size row
    awg: str
    section_mm2: str
    conductor_d_mm: str
    actor: Actor
    now: datetime


def _sync_gost_awg(uow: UnitOfWork, before: WireGauge | None, after: WireGauge | None) -> None:
    """Keeps the workshop ГОСТ section → AWG map (`gost_awg`, read by `gost_awg_map` and the ETK build) in step with
    the size table: the entry of the old section goes if it was this row's, the new section gets this row's AWG."""
    entries = list(uow.references.list())
    drop: set[str] = set()
    if before is not None and before.awg_number is not None:
        key = section_key(before.section_mm2)
        drop |= {key} if any(entry.kind == ReferenceKind.GOST_AWG and entry.normalized_key == key and entry.value == str(before.awg_number) for entry in entries) else set()
    fresh = gauge_gost_awg([after]) if after is not None else {}
    drop |= set(fresh)
    kept = [entry for entry in entries if not (entry.kind == ReferenceKind.GOST_AWG and entry.normalized_key in drop)]
    if fresh:
        position = max((entry.position for entry in kept if entry.kind == ReferenceKind.GOST_AWG), default=-1) + 1
        kept += [ReferenceEntry.create(ReferenceKind.GOST_AWG, key.replace(".", ","), str(awg), position)
                 for key, awg in fresh.items()]
    if [(entry.kind, entry.normalized_key, entry.value) for entry in kept] != [(entry.kind, entry.normalized_key, entry.value) for entry in entries]:
        validate_entries(tuple(kept))
        uow.references.replace(tuple(kept))


def save_gauge_in(command: SaveGaugeCommand, uow: UnitOfWork, details: Mapping[str, str] | None = None) -> WireGauge:
    """The size row save inside an open unit of work (nothing committed), audited; `details` go into the audit."""
    gauges = uow.cable_structure.gauges()
    before = next((gauge for gauge in gauges if gauge.id == command.gauge_id), None)
    if command.gauge_id is not None and before is None:
        raise LookupError("Сечение не найдено — откройте таблицу заново")
    gauge = WireGauge.create(
        id=command.gauge_id, awg=command.awg, section_mm2=command.section_mm2,
        conductor_d_mm=command.conductor_d_mm,
        position=before.position if before else max((item.position for item in gauges), default=-1) + 1,
    )
    validate_gauges([item for item in gauges if item.id != gauge.id] + [gauge])
    uow.cable_structure.save_gauge(gauge)
    _sync_gost_awg(uow, before, gauge)
    _audit("references.wire_gauge_saved", command.actor, command.now, {
        "gauge_id": str(gauge.id), "awg": gauge.awg, "section_mm2": section_key(gauge.section_mm2),
        "created": before is None, **(details or {}),
    }, uow)
    return gauge


def save_gauge(command: SaveGaugeCommand, uow: UnitOfWork) -> WireGauge:
    with uow:
        gauge = save_gauge_in(command, uow)
        uow.commit()
    return gauge


def delete_equipment(record_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> TechOperationRecord:
    return delete_record(record_id, actor, now, uow, equipment_only=True)


def delete_record(record_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork, reason: str = "",
                  *, equipment_only: bool = False, catalog_only: bool = False,
                  places: Callable[[TechOperationRecord, UnitOfWork], Sequence[str]] | None = None) -> TechOperationRecord:
    """Удаляет строку таблицы «Базы данных» (владелец 20.10.2026: слитые дубли БД.КОАКС не должны висеть на экране).
    Всё в одной транзакции: строка уходит, а в журнал пишется `references.record_deleted` с её полной старой записью —
    по нему строку можно восстановить. Ссылки по имени (партии, комплекты, техкарты) проверяет только `places` (экран,
    REF-W15: `reference_usage.every_place`, читается под замком записи): нашлось место — `RecordInUseError`, ничего не
    удалено. Без `places` это дело вызывающего: он решает, можно ли удалять."""
    with uow:
        record = _editable(record_id, uow)
        if equipment_only and record.tab not in EQUIPMENT_TABS:
            raise ReferenceValidationError("Запись не относится к оборудованию")
        if catalog_only and record.tab not in MATERIAL_CATALOG_TABS:
            raise ReferenceValidationError("Удаление доступно в таблицах термоусадки и оболочек")
        if places is not None and (found := places(record, uow)):
            raise RecordInUseError(found)
        uow.tech_operations.delete(record_id)
        _audit("references.record_deleted", actor, now, {
            "record_id": str(record.id), "tab": record.tab.value, "display_text": record.display_text,
            "sort_key": record.sort_key, "source_sheet": record.source_sheet, "mirror_key": record.mirror_key,
            "edited_in_erp": record.edited_in_erp, "fields": dict(record.fields), "reason": reason,
        }, uow)
        uow.commit()
    return record


def delete_gauge(gauge_id: UUID, actor: Actor, now: datetime, uow: UnitOfWork) -> None:
    """A size row no hook-up wire uses (the FK refuses the rest, this says it in words first)."""
    with uow:
        gauge = next((item for item in uow.cable_structure.gauges() if item.id == gauge_id), None)
        if gauge is None:
            raise LookupError("Сечение не найдено — откройте таблицу заново")
        used = uow.cable_structure.gauge_usage().get(gauge_id, 0)
        if used:
            raise ReferenceValidationError(f"На этом сечении {used} монтажных проводов — сначала смените им сечение")
        uow.cable_structure.delete_gauge(gauge_id)
        _sync_gost_awg(uow, gauge, None)
        _audit("references.wire_gauge_deleted", actor, now, {"gauge_id": str(gauge_id), "awg": gauge.awg}, uow)
        uow.commit()


# --- «Монтажные провода» ---

@dataclass(frozen=True)
class SaveHookupCommand:
    record_id: UUID  # the БД.ПРОВ row
    series: str
    gauge_id: UUID
    insulation: str
    outer_d_mm: str
    voltage_v: str
    temp_min_c: str
    temp_max_c: str
    old: HookupWire | None  # what the screen showed (None — not structured yet); stale otherwise
    actor: Actor
    now: datetime
    conductor_material: str | None = None  # None — keep what is stored (the screen does not edit it yet)
    insulation_thickness_mm: str | None = None


def _same_hookup(left: HookupWire | None, right: HookupWire | None) -> bool:
    fields = ("series", "gauge_id", "insulation", "outer_d_mm", "voltage_v", "temp_min_c", "temp_max_c")
    if left is None or right is None:
        return left is None and right is None
    return all(getattr(left, name) == getattr(right, name) for name in fields)


def save_hookup_in(command: SaveHookupCommand, uow: UnitOfWork,
                   details: Mapping[str, str] | None = None) -> tuple[HookupWire, TechOperationRecord]:
    """The structure of a hook-up wire: series, its conductor (a size row), insulation, outer Ø, voltage and
    temperature. The БД.ПРОВ row is written in step (only the cells whose meaning changed), so the warehouse, the
    harness catalogue and the ETK generator read the same values. Inside an open unit of work, nothing committed;
    `details` go into the audit."""
    open_tables(uow)
    record = uow.tech_operations.get(command.record_id)
    if record is None or record.tab not in CABLE_TABS:
        raise LookupError("Провод не найден в БД.ПРОВ")
    hold_group(record, uow)  # the structure is written into every colour of the mark
    record = held_record(record.id, uow)
    refuse_archived(record, uow, fresh=True)
    mark = cable_mark(record)
    current = uow.cable_structure.hookup(normalized_cable_key(mark))
    if not _same_hookup(current, command.old):
        raise StaleRecordError("Провод уже поменяли — откройте его заново")
    gauges = uow.cable_structure.gauges()
    gauge = next((item for item in gauges if item.id == command.gauge_id), None)
    if gauge is None:
        raise ReferenceValidationError("Выберите сечение из таблицы сечений")
    wire = HookupWire.create(
        id=current.id if current else None, mark=mark, series=command.series, gauge_id=gauge.id,
        insulation=command.insulation, outer_d_mm=command.outer_d_mm, voltage_v=command.voltage_v,
        temp_min_c=command.temp_min_c, temp_max_c=command.temp_max_c,
        conductor_material=(current.conductor_material if current else "") if command.conductor_material is None
        else command.conductor_material,
        insulation_thickness_mm=(current.insulation_thickness_mm if current else None)
        if command.insulation_thickness_mm is None else command.insulation_thickness_mm,
    )
    uow.cable_structure.save_hookup(wire, command.now)
    changes = written_back_fields(record.fields, wire, gauge, gauges)
    if changes:
        fields = {**record.fields, **changes}
        record = replace(record, fields=fields, edited_in_erp=True)
        record = replace(record, normalized_search=_search_text(record))
        uow.tech_operations.save(record)
    with archived_written_here(uow) as archived:
        for sibling in wire_siblings(record, uow):  # the structure is the mark's: every colour says the same, archived too
            follow = written_back_fields(sibling.fields, wire, gauge, gauges)
            if follow:
                moved = replace(sibling, fields={**sibling.fields, **follow}, edited_in_erp=True)
                uow.tech_operations.save(replace(moved, normalized_search=_search_text(moved)))
                _note_archived(moved, uow)
    _audit("references.hookup_wire_saved", command.actor, command.now, {
        "record_id": str(record.id), "mark": mark, "gauge_id": str(gauge.id), "created": current is None,
        "fields_written": sorted(changes), **archived_detail(archived), **(details or {}),
    }, uow)
    return wire, record


def save_hookup(command: SaveHookupCommand, uow: UnitOfWork) -> tuple[HookupWire, TechOperationRecord]:
    with uow:
        result = save_hookup_in(command, uow)
        uow.commit()
    return result


def _follow_wire_edit(uow: UnitOfWork, before: TechOperationRecord, after: TechOperationRecord, edited: set[str],
                      now: datetime) -> None:
    """A БД.ПРОВ edit of a structured wire's mirrored cells (or its mark) moves the structure with it."""
    wire = uow.cable_structure.hookup(normalized_cable_key(cable_mark(before))) if cable_mark(before) else None
    if wire is None:
        return
    mark = cable_mark(after)
    if not normalized_cable_key(mark):
        raise ReferenceValidationError("Марка провода обязательна")
    refreshed = refreshed_hookup(wire, mark, after.fields, edited, uow.cable_structure.gauges())
    if refreshed.mark_key != wire.mark_key and wire_siblings(before, uow):
        # one colour moved to another mark: the structure stays with the mark's other colours; the new mark takes a
        # copy unless it has its own
        if uow.cable_structure.hookup(refreshed.mark_key) is None:
            uow.cable_structure.save_hookup(replace(refreshed, id=uuid4()), now)
        return
    uow.cable_structure.save_hookup(refreshed, now)


def structure_hookups(actor: Actor, now: datetime, uow_factory, *, dry_run: bool = False) -> dict[str, object]:
    """Idempotent: every монтажный БД.ПРОВ wire without a structure gets one when its size is in the table (the same
    rule the 0089 migration applied); a structured wire is never touched. Returns the counts and the marks left for
    the owner with the reason."""
    catalog = cable_catalog(uow_factory())
    created: list[HookupWire] = []
    left: list[str] = []
    for row in catalog.rows:
        if row.kind != CableKind.WIRE or row.record is None or row.key in catalog.hookups:
            continue
        if hookup_series(row.cable) is None:  # a mark of no series of the база монтажных gets no structure
            left.append(f"{row.cable}: {NOT_HOOKUP_REASON}")
            continue
        if row.key in {item.mark_key for item in created}:  # another colour of a mark structured just now
            continue
        parsed = parse_hookup(row.cable, row.record.fields, catalog.gauges)
        wire = hookup_from_parse(row.cable, parsed)
        if wire is None:
            left.append(f"{row.cable}: {parsed.problem or 'повтор марки'}")
            continue
        created.append(wire)
    uow = uow_factory()
    with uow:
        for wire in created:
            uow.cable_structure.save_hookup(wire, now)
        _audit("references.hookup_wires_structured", actor, now, {"created": len(created), "left": len(left), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {"created": len(created), "structured_before": len(catalog.hookups), "left": left}


# --- «Коаксиальные кабели»: the seed file ---

def import_coax_cards(document, actor: Actor, now: datetime, uow: UnitOfWork, *, dry_run: bool = False) -> dict[str, int]:
    """Idempotent load of the coax card file: cards matched by name key are rewritten from it, new ones added, ones
    the file no longer names removed. Run again with a corrected file — no migration needed."""
    cards = cards_from_seed(document)
    with uow:
        result = uow.cable_structure.replace_cards(cards, now)
        _audit("references.coax_cards_imported", actor, now, {**result, "cards": len(cards), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {**result, "cards": len(cards)}


def import_coax_names(document, actor: Actor, now: datetime, uow: UnitOfWork, *, dry_run: bool = False) -> dict[str, object]:
    """Idempotent load of the supplier file (`coax-articles.json`) after the cards: each card gets its full name and
    aliases (`cable_structure.names_from_articles`); a card the file does not name has none. Nothing is renamed: the
    card keeps its mark, the D-table its «Кабель». Returns the counts and what was left out, with the reason."""
    with uow:
        cards = uow.cable_structure.cards()
        plan = names_from_articles(document, cards)
        validate_aliases(plan.names, cards)
        result = uow.cable_structure.replace_names(plan.names)
        aliases = sum(len(item.aliases) for item in plan.names.values())
        _audit("references.coax_names_imported", actor, now, {
            **result, "aliases": aliases, "refused": len(plan.refused), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {**result, "cables": len(document.get("cables") or []), "aliases": aliases, "family_only": plan.family_only,
            "variants": plan.variants, "no_card": list(plan.no_card), "refused": list(plan.refused)}


def coax_dia_rows(uow: UnitOfWork, limit: int = 100_000) -> list[dict[str, str]]:
    """The D1·D2·D3 table as the ETK generator and the harness catalogue read it, over an open unit of work: the
    СПР.КАБ · коаксиал rows in their order, then one row per other name of a cable (`alias_dia_rows`) — so a BOM that
    names the cable by its full name, an article or another spelling of the mark gets the same D1–D3. Rows are only
    appended, for names without a row of their own: every name found before finds the same row."""
    records = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=limit)
    index = {key: record.fields for key, record in diameter_index(records).items()}
    return [dict(record.fields) for record in records] + alias_dia_rows(index, uow.cable_structure.cards(), DIAMETERS)


def apply_coax_vocabulary(document, actor: Actor, now: datetime, uow: UnitOfWork, *, dry_run: bool = False) -> dict[str, object]:
    """One-off (`load_cables --coax-vocabulary`): the БД.ПРОВ coax cells «Тип провода», «Изоляция», «Экран» get the
    terms of the coax vocabulary (`coax-vocabulary.json`, map entries of «БД.ПРОВ»). Only a cell that still holds the
    old text is rewritten; the row is marked edited in ERP, so a mirror reload keeps it. A second run changes nothing."""
    by_mark: dict[str, list] = {}
    for cell in vocabulary_cells(document):
        by_mark.setdefault(cell.mark_key, []).append(cell)
    rewritten: list[str] = []
    problems: list[str] = []
    found: set[str] = set()
    with uow:
        for record in uow.tech_operations.list(tab=CABLE_TABS, query="", limit=40_000):
            key = cable_key(cable_mark(record))
            if key not in by_mark:
                continue
            found.add(key)
            changes, row_problems = vocabulary_changes(record.fields, by_mark[key])
            problems += row_problems
            if not changes:
                continue
            updated = replace(record, fields={**record.fields, **changes}, edited_in_erp=True)
            uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))
            rewritten += [f"{cable_mark(record)}, {name}: «{record.fields.get(name, '')}» → «{value}»"
                          for name, value in changes.items()]
        missing = sorted(group[0].mark for key, group in by_mark.items() if key not in found)
        _audit("references.coax_vocabulary_applied", actor, now, {
            "cells": len(rewritten), "problems": len(problems), "missing": len(missing), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {"cells": sum(len(group) for group in by_mark.values()), "rewritten": rewritten, "problems": problems,
            "missing": missing}


@dataclass(frozen=True)
class SetCoaxDiametersCommand:
    cable: str
    dia_id: UUID | None  # the D-table row the screen showed (None — the cable had none)
    old: dict[str, str]
    value: dict[str, str]
    actor: Actor
    now: datetime


def set_coax_diameters_in(command: SetCoaxDiametersCommand, uow: UnitOfWork,
                          details: Mapping[str, str] | None = None) -> TechOperationRecord:
    """D1·D2·D3 of a coax cable from «Коаксиальные кабели» (owner 04.10.2026; the SUPPLYMAP portal keeps СПР.КАБ
    view-only, ERP edits it here). The row edited is the one the generator uses for the name (the last of its key); a
    cable without one gets a new D-table row named as the cable, so the generator finds it by that name. Values are
    numbers in mm or empty; the old values must match (stale otherwise). The row is marked edited in ERP, so a mirror
    reload keeps it. Inside an open unit of work, nothing committed; `details` go into the audit."""
    key = normalized_cable_key(command.cable)
    _lock_diameters(uow, key)  # a rename of the cable carries the row away (`_check_mark_kept`)
    current = diameter_index(uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10_000)).get(key)
    if current is not None:
        hold_records(uow, [current.id])
        current = held_record(current.id, uow)
        if cable_key(dia_cable(current)) != key:
            raise StaleRecordError("Диаметры этого кабеля уже поменяли — откройте его заново")
    kept = current.fields if current is not None else {}
    # a D value the save does not change stays as stored («—» of the sheet): only what is written is checked (REFA-05)
    values = {name: (str(kept.get(name, "")).strip()
                     if str(command.value.get(name, "")).strip() == str(kept.get(name, "")).strip()
                     else clean_diameter(name, command.value.get(name, ""))) for name in DIAMETERS}
    if (current.id if current else None) != command.dia_id:
        raise StaleRecordError("Диаметры этого кабеля уже поменяли — откройте его заново")
    if current is None:
        if not any(values.values()):
            raise ReferenceValidationError("Заполните хотя бы один диаметр")
        cable = str(command.cable).strip()
        # After every sheet row («00001»…): the list order is the generator's, a new name must not reorder twins.
        record = TechOperationRecord.create(
            tab=TechOperationTab.KAB_COAX, display_text=cable, search_text="", source_sheet="",
            sort_key=f"99999 {cable}", fields={"Кабель": cable, **values}, edited_in_erp=True,
        )
        event = "references.tech_record_created"
    else:
        stale = [name for name in DIAMETERS
                 if str(current.fields.get(name, "")).strip() != str(command.old.get(name, "")).strip()]
        if stale:
            raise StaleRecordError(f"{', '.join(stale)}: уже поменяли — откройте кабель заново")
        record = replace(current, fields={**current.fields, **values}, edited_in_erp=True)
        record = replace(record, normalized_search=_search_text(record))
        event = "references.tech_record_edited"
    uow.tech_operations.save(record)
    _audit(event, command.actor, command.now, {
        "record_id": str(record.id), "tab": record.tab.value, "fields": list(DIAMETERS), **(details or {}),
    }, uow)
    return record


def set_coax_diameters(command: SetCoaxDiametersCommand, uow: UnitOfWork) -> TechOperationRecord:
    with uow:
        record = set_coax_diameters_in(command, uow)
        uow.commit()
    return record


def load_generic_connectors(document, actor: Actor, now: datetime, uow: UnitOfWork, *, dry_run: bool = False) -> dict[str, object]:
    """«Общий стандарт» connectors of БД.КОАКС from `coax-connectors-generic.json` (owner 02.12.2026: when the maker is
    unknown but the series is known — one card per series and gender, maker «общий стандарт», «КСВН по полосам» from
    the series' interface standard where a reliable source exists; the source stays in the row for the audit only).
    Idempotent, run by `load_cables`: a missing generic row is created; an existing one gets only empty band cells; a
    maker's row is never touched (generic articles end in «(общий стандарт)»)."""
    from .coax_vswr import GENERIC_MAKER
    from .coax_vswr_bands import VSWR_BANDS_COLUMN, VSWR_BANDS_SOURCE_COLUMN, bands_problem, bands_text, parse_vswr_bands

    entries = []
    for position, item in enumerate(document.get("connectors") or []):
        article = " ".join(str(item.get("article") or "").split())
        kind = " ".join(str(item.get("type") or "").split())
        if not article.endswith(f"({GENERIC_MAKER})") or not kind:
            raise ValueError(f"Общий разъём №{position + 1}: нужен тип и артикул, оканчивающийся «({GENERIC_MAKER})»")
        bands = item.get("bands") or []
        if bands and (bands_problem(bands) or not str(item.get("source") or "").strip()):
            raise ValueError(f"{article}: полосы КСВН не читаются или нет источника")
        entries.append({"article": article, "type": kind, "source": " ".join(str(item.get("source") or "").split()),
                        "bands": bands_text(parse_vswr_bands(bands)) if bands else ""})
    created: list[str] = []
    filled: list[str] = []
    with uow:
        existing = {" ".join(str(record.fields.get("Артикул") or record.fields.get("coaxArticle") or "").casefold().split()): record
                    for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=40_000)}
        for entry in entries:
            record = existing.get(entry["article"].casefold())
            band_cells = ({VSWR_BANDS_COLUMN: entry["bands"], VSWR_BANDS_SOURCE_COLUMN: entry["source"]}
                          if entry["bands"] else {})
            if record is None:
                record = TechOperationRecord.create(
                    tab=TechOperationTab.COAX, display_text=entry["article"], search_text="", source_sheet="",
                    sort_key=f"99999 {entry['article']}", edited_in_erp=True,
                    fields={"Артикул": entry["article"], "Тип/Серия": entry["type"], "Производитель": GENERIC_MAKER,
                            "Провод": "", **band_cells})
                created.append(entry["article"])
            elif band_cells and not str(record.fields.get(VSWR_BANDS_COLUMN) or "").strip():
                record = replace(record, fields={**record.fields, **band_cells}, edited_in_erp=True)
                filled.append(entry["article"])
            else:
                continue
            uow.tech_operations.save(replace(record, normalized_search=_search_text(record)))
        _audit("references.coax_generic_connectors_loaded", actor, now, {
            "created": len(created), "filled": len(filled), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {"connectors": len(entries), "created": created, "filled": filled}


def fill_connector_vswr_bands(document, actor: Actor, now: datetime, uow: UnitOfWork, *, dry_run: bool = False) -> dict[str, object]:
    """«КСВН по полосам» of the БД.КОАКС connectors from `coax-connector-vswr-bands.json` (owner 01.12.2026: the norm by
    the components takes each connector's VSWR in the actual band). Idempotent, run by `load_cables` on every update:
    an empty cell gets the file's bands and source, the same text is left alone, another text stays (the owner's or a
    later document's) and is reported. The row is marked edited in ERP — a mirror reload keeps it."""
    from .coax_vswr_bands import seed_changes, seed_entries

    entries = seed_entries(document)
    written: list[str] = []
    kept: list[str] = []
    found: set[str] = set()
    with uow:
        for record in uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=40_000):
            changes, problem = seed_changes(record.fields, entries)
            article = " ".join(str(record.fields.get("Артикул") or "").casefold().split())
            if problem or changes or any(" ".join(item["article"].casefold().split()) == article for item in entries):
                found.add(article)
            if problem:
                kept.append(problem)
            if not changes:
                continue
            updated = replace(record, fields={**record.fields, **changes}, edited_in_erp=True)
            uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))
            written.append(f"{record.fields.get('Артикул')} ({record.fields.get('Провод') or '—'})")
        missing = sorted(item["article"] for item in entries if " ".join(item["article"].casefold().split()) not in found)
        _audit("references.coax_vswr_bands_filled", actor, now, {
            "rows": len(written), "kept": len(kept), "missing": len(missing), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {"connectors": len(entries), "written": written, "kept": kept, "missing": missing}


def apply_reference_corrections(document, actor: Actor, now: datetime, uow: UnitOfWork, *,
                                dry_run: bool = False) -> dict[str, object]:
    """Cells of БД.КОАКС and «Коаксиальные кабели» corrected by the maker's document (`coax-reference-corrections.json`,
    `coax_corrections`): a cell with the file's old value gets the new one and a journal line in «Источник данных»; a
    cell with the new value is left alone; a correction the row's journal already shows (the owner took it back) is
    not written again; any other value — kept and reported. Idempotent, run by `load_cables` on every update; the row
    is marked edited in ERP — a mirror reload keeps it. Returns {corrections, written, kept, missing, entries: [{label,
    written, already, differs, reverted}]} — one summary per correction of the file."""
    from .coax_corrections import ALREADY, DIFFERS, REVERTED, WRITTEN, correction_changes, correction_entries, correction_outcomes

    entries = correction_entries(document)
    written: list[str] = []
    kept: list[str] = []
    tally = [{WRITTEN: 0, ALREADY: 0, DIFFERS: 0, REVERTED: 0} for _entry in entries]
    day = now.strftime("%d.%m.%Y")
    with uow:
        for base, tab in (("coax", TechOperationTab.COAX), ("cab_coax", TechOperationTab.CAB_COAX)):
            for record in uow.tech_operations.list(tab=tab, query="", limit=40_000):
                for index, outcome in correction_outcomes(record.fields, entries, base):
                    tally[index][outcome] += 1
                changes, problems = correction_changes(record.fields, entries, base, day)
                kept += problems
                if not changes:
                    continue
                updated = replace(record, fields={**record.fields, **changes}, edited_in_erp=True)
                uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))
                written += [f"{record.display_text}: {column} → «{value}»" for column, value in changes.items()
                            if column != "Источник данных"]
        summary = [{"label": " / ".join(entry["match"].values()) + f" — {entry['field']} «{entry['old']}» → «{entry['new']}»",
                    "base": entry["base"], **counts} for entry, counts in zip(entries, tally)]
        missing = [item["label"] for item in summary if not any(item[key] for key in (WRITTEN, ALREADY, DIFFERS, REVERTED))]
        _audit("references.coax_corrections_applied", actor, now, {
            "cells": len(written), "kept": len(kept), "missing": len(missing), "dry_run": dry_run}, uow)
        if not dry_run:
            uow.commit()
    return {"corrections": len(entries), "written": written, "kept": kept, "missing": missing, "entries": summary}
