"""База монтажных проводов из файла (owner 12.10.2026: «нормальная база монтажных проводов UL1061 UL1571 UL1007
UL3239 НВ-4 600 ПВАМ МГТФ МГШВ МС 16-13 МС 15-11 МК 26-13 ПУГВ, полный набор параметров, остальные марки туда не
заноси»).

`import_hookups(uow, payload, actor, now, dry_run)` takes the parsed `backend/data/cables/hookup-wires.json` (not a
path: the CLI `load_cables --hookups` and a future HTTP import call the same function) and returns an `ImportReport`.

Payload (version 1); P = null | {"value": number | string | array, "source": string}, null = leave what is stored:
    {"version": 1,
     "gauges": [{"awg": str | int | null, "section_mm2": number, "conductor_dia_mm": P, "source": str}],
     "series": [{"key": str, "aliases": [str], "standard": P, "conductor_material": P, "insulation_material": P,
                 "voltage_v": P, "temp_min_c": P, "temp_max_c": P, "colors": P,
                 "sizes": [{"mark": str, "awg": str | int | null, "section_mm2": number, "strands": P,
                            "conductor_dia_mm": P, "insulation_thickness_mm": P, "outer_dia_mm": P,
                            optional "voltage_v" / "temp_min_c" / "temp_max_c" / "colors": P (beat the series)}]}],
     "was": [...]}  — «was» is the file author's change log, ignored here.

A file that is not this format at all is refused whole; a bad gauge, series or size is refused alone with its reason
(`ImportReport.refused`) and the rest applies. Steps, all in one transaction (a dry run rolls it back):
1. sizes «Сечения AWG ↔ мм²»: a size the table lacks is added (the `gost_awg` map kept in step); a size the table has
   with other values is only reported — the table is the owner's.
2. sizes of every series: matched to БД.ПРОВ rows by series (`cables.hookup_series`) + size row (AWG or section),
   not by the mark text («МГТФ 0,2» = «МГТФ 0,20»). A matched row keeps its id and mark; the cells the file gives are
   written (only a changed meaning), the row is marked edited in ERP so a mirror reload keeps it; its structure is
   created or updated. A size no row has becomes a new БД.ПРОВ row with its structure. Nothing is renamed or deleted.
3. report: the БД.ПРОВ marks the shape rule calls монтажный whose mark is of no series of the база монтажных (they
   stay монтажные without a structure; «прочие» closed 20.10.2026) — a picture of the table as it is, not something
   the load does (the load never writes «Тип провода» / «Число жил» / the mark).
Run twice — the second run changes nothing.

`fill_empty=True` (owner 13.10.2026, after a prod dry run would have rewritten 63 filled cells: «UL 758; AWM Style
1061» → «UL 758, AWM Style 1061», the real colours of ПВАМ 0,35 → the series palette): only EMPTY places are written —
a БД.ПРОВ cell that is blank, a structure value that is not known; «Источник данных» only when blank, then with the
sources of the cells this run fills. No size is added to the size table, no БД.ПРОВ row is created (both reported in
`refused` with the reason), step 3 is skipped (`moved_out_of_montage` stays empty). The structure's series and size
are kept as stored. `hookup-wires.strands-colors.json` is the payload for it: the strand lay of НВ-4, ПВАМ, МС 15-11,
ПуГВ, МГШВ and the series colours of ПВАМ and ПуГВ, cut from `hookup-wires.json`.

`import_rows(table, uow, rows, …)` (below) loads rows into one table by its natural key through the shared bulk
import (`app/shared/bulk_import.py`): БД.ТЕР / БД.КОАКС / БД.ПРОВ / БД.МАТ / БД.ОБ, the maps «ссылка → поставщик»,
«изготовитель → страна», ГОСТ → AWG and «Сечения AWG ↔ мм²» — see `ROW_TABLES` and docs/api-references.md. A БД.ПРОВ row
is in one cable list (20.10.2026): a new row takes the list from «Вид кабеля» (`KIND_FIELD`) or by the rule and only that
list's columns; a filled cell of another list's column refuses the row, «Вид кабеля» never moves a stored row."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from collections.abc import Set
from typing import Any, Callable, Mapping, Sequence
from uuid import UUID

from pydantic import Field, SerializeAsAny

from app.shared.bulk_import import (
    AUDIT_KEYS_MAX, DUPLICATE_REASON, MAX_IMPORT_ROWS, ImportRateLimiter, ImportRefusal, ImportReport as RowsReport, ImportRowIn,
    ImportTable, ImportTooLarge, RowRefused, clean_value,
    STALE_REASON, row_key, run_import,
)
from app.shared.events import AuditEvent
from app.shared.identity import Actor

from .application import (
    UnitOfWork, _audit, _archived_follow_load, _check_wire_row, _join_group, _kind_rule, _same_wire_mark, _search_text, _sync_gost_awg,
    _twin_identities, _wire_fields, wires_by_identity,
    archived_detail, archived_message, archived_record_reasons, existing_record, hold_load, hold_records, lock_new_identities, row_name, row_savepoint,
    cable_custom_columns, cable_overrides, custom_columns, material_columns, removed_columns,
)
from .domain import EQUIPMENT_TABS, MATERIAL_TABS, MATERIAL_CATALOG_TABS
from .equipment_catalogs import CATALOG_COLUMNS, CATALOG_TYPES
from .equipment import EXTRA_KEYS, NAME_KEYS, sync_name_edits, updated_display
from .lugs import ter_kind_of
from .cable_structure import (
    AWG_FIELD, INSULATION_FIELD, MIRRORED_FIELDS, OUTER_FIELD, SECTION_FIELD, TEMP_MAX_FIELD, TEMP_MIN_FIELD,
    VOLTAGE_FIELD, HookupWire, WireGauge, decimal_or_none, leading_int, parse_hookup, refreshed_hookup, section_key,
    shown, validate_gauges,
)
from .cables import CABLE_KIND_LABELS, MARK_FIELD, CableKind, cable_mark, diameter_index, hookup_series, left_hookups
from .wire_makers import STANDARD_FIELD
from .core_colors import CORE_COLORS_FIELD, core_colors_problem
from .domain import (
    BASE_COLUMNS, CABLE_COLUMNS, CABLE_DROPPED, CABLE_KIND_BY_TAB, CABLE_KIND_VALUES, CABLE_NEW_ROW_EXTRA, CABLE_TABS,
    CABLE_WRITABLE, COUNTRY_BY_MANUFACTURER, SUPPLIER_BY_LINK, TERMINAL_TABS, VALUE_CHECKS, ReferenceEntry, cable_list_own, cable_tab,
    ReferenceKind, ReferenceValidationError, TechOperationRecord, StaleRecordError, TechOperationTab, TerminalTwin, TerminalTwinError, WIRE_COLOR_FIELD,
    WIRE_ROW_OWN, ExistingRecord, ExistingRecordError,
    cable_key, cable_twin_key, checked_values, color_key, family_root, tab_family,
    normalized_manufacturer_key, normalized_section_key, normalized_supplier_key, split_colors, validate_entries,
    wire_color_rows, wire_twin_key,
)
from .technology import (
    AWG, NUMBER_EXPECTED, PullForceUnread, _TECH_SCHEMA, _article_key, _range_indexes, _resolve_schema, awg_text, checked_numbers,
    contact_gender,
    is_coax_cable_column, normalize_material, plain_minus,
    pull_force_newtons, schema_display_text, schema_keys, sync_schema_fields, terminal_card_fields,
    terminal_card_indexes, terminal_card_problems, terminal_field_twins,
)

HOOKUP_SEED_VERSION = 1
TYPE_FIELD = "Тип провода"
STRANDS_FIELD = "Жила: проволок × диаметр, мм"
CORES_FIELD = "Число жил"
COLORS_FIELD = "Цвета"
SOURCE_FIELD = "Источник данных"
_SOURCE_SEPARATOR = "; "
# Colour names a datasheet gives in English → the shop's words.
_COLOR_WORDS = {
    "black": "чёрный", "white": "белый", "red": "красный", "blue": "синий", "light blue": "голубой",
    "green": "зелёный", "yellow": "жёлтый", "orange": "оранжевый", "brown": "коричневый", "violet": "фиолетовый",
    "purple": "фиолетовый", "gray": "серый", "grey": "серый", "pink": "розовый", "natural": "натуральный",
    "clear": "прозрачный", "transparent": "прозрачный", "green/yellow": "жёлто-зелёный", "yellow/green": "жёлто-зелёный",
}


class HookupSeedError(ReferenceValidationError):
    """The file is not the format at all (no version 1, no lists): refused whole."""

    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__(f"Файл базы монтажных проводов не принят ({len(errors)}): " + "; ".join(errors[:20])
                         + ("; …" if len(errors) > 20 else ""))


@dataclass(frozen=True)
class Sourced:
    value: object  # Decimal | int | str
    source: str


@dataclass(frozen=True)
class SeedGauge:
    awg: str | None
    section_mm2: Decimal
    conductor_d_mm: Sourced | None
    source: str


@dataclass(frozen=True)
class SeedSize:
    mark: str
    awg: str | None
    section_mm2: Decimal
    strands: Sourced | None
    conductor_dia_mm: Sourced | None
    insulation_thickness_mm: Sourced | None
    outer_dia_mm: Sourced | None
    voltage_v: Sourced | None  # the size's own value, else the series'
    temp_min_c: Sourced | None
    temp_max_c: Sourced | None
    colors: Sourced | None


@dataclass(frozen=True)
class SeedSeries:
    key: str  # the база монтажных series key («МС 16-13»)
    standard: Sourced | None
    conductor_material: Sourced | None
    insulation_material: Sourced | None
    sizes: tuple[SeedSize, ...]


@dataclass(frozen=True)
class HookupSeed:
    gauges: tuple[SeedGauge, ...]
    series: tuple[SeedSeries, ...]
    refused: tuple[dict, ...] = ()  # [{"key": mark | size | path, "reason"}] — left out, the rest goes on

    @property
    def sizes(self) -> int:
        return sum(len(item.sizes) for item in self.series)


# --- validation ---

class _Reader:
    def __init__(self) -> None:
        self.errors: list[str] = []

    def fail(self, path: str, message: str) -> None:
        self.errors.append(f"{path}: {message}")

    def get(self, item: Mapping, name: str, path: str, *, required: bool = True):
        if name not in item:
            if required:
                self.fail(f"{path}.{name}", "нет поля")
            return None
        return item[name]

    def number(self, path: str, raw: object, *, signed: bool = False, whole: bool = False):
        if isinstance(raw, bool):
            number = None
        else:
            number = decimal_or_none(raw) if isinstance(raw, (int, float, str)) else None
        if number is None:
            self.fail(path, "нужно число")
            return None
        if whole and number != number.to_integral_value():
            self.fail(path, "нужно целое число")
            return None
        if not signed and number <= 0:
            self.fail(path, "нужно число больше нуля")
            return None
        return int(number) if whole else number

    def awg(self, path: str, raw: object) -> str | None:
        if raw is None:
            return None
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            self.fail(path, "AWG — строка, целое число или null")
            return None
        try:
            return WireGauge.create(awg=str(raw), section_mm2="1").awg
        except ReferenceValidationError as error:
            self.fail(path, str(error))
            return None

    def text(self, path: str, raw: object, *, required: bool = True) -> str:
        if isinstance(raw, str) and raw.strip():
            return " ".join(raw.split())
        if required or raw is not None:
            self.fail(path, "нужна непустая строка")
        return ""

    def sourced(self, item: Mapping, name: str, path: str, kind: str, *, required: bool = True) -> Sourced | None:
        """P: null or {"value", "source"}; `kind` — positive | signed_int | positive_int | text | colors."""
        path = f"{path}.{name}"
        if name not in item:
            if required:
                self.fail(path, "нет поля (null — значение не известно)")
            return None
        raw = item[name]
        if raw is None:
            return None
        if not isinstance(raw, Mapping) or "value" not in raw or "source" not in raw:
            self.fail(path, "нужно null или {\"value\", \"source\"}")
            return None
        source = self.text(f"{path}.source", raw["source"])
        value = raw["value"]
        if kind == "positive":
            parsed = self.number(f"{path}.value", value)
        elif kind == "positive_int":
            parsed = self.number(f"{path}.value", value, whole=True)
        elif kind == "signed_int":
            parsed = self.number(f"{path}.value", value, signed=True, whole=True)
        elif kind == "colors":
            parsed = _colors(value) if isinstance(value, (str, list)) else None
            if not parsed:
                self.fail(f"{path}.value", "нужна строка или список цветов")
        else:  # text: a number is kept as the sheet shows it («7×0,127» is text, 1 is «1»)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                parsed = shown(Decimal(str(value)))
            else:
                parsed = self.text(f"{path}.value", value)
        if parsed is None or parsed == "" or not source:
            return None
        return Sourced(parsed, source)


def _colors(value: object) -> str:
    items = value if isinstance(value, list) else str(value).split(",")
    words = []
    for item in items:
        if not isinstance(item, str) or not item.strip():
            return ""
        word = " ".join(item.split())
        words.append(_COLOR_WORDS.get(word.casefold(), word))
    return ", ".join(words)


def hookup_seed(payload: object, series_of: Callable[[str], str | None] = hookup_series) -> HookupSeed:
    """The parsed file → a checked seed. A file that is not the format at all (no version 1, no `gauges` / `series`
    lists) is refused whole (`HookupSeedError`); a bad gauge, series or size is refused alone with its reason
    (`HookupSeed.refused`) and the rest goes on."""
    if not isinstance(payload, Mapping):
        raise HookupSeedError(["файл: нужен объект JSON"])
    errors = []
    if payload.get("version") != HOOKUP_SEED_VERSION:
        errors.append(f"version: ожидается {HOOKUP_SEED_VERSION}")
    for name in ("gauges", "series"):
        if not isinstance(payload.get(name), list):
            errors.append(f"{name}: нужен список")
    if errors:
        raise HookupSeedError(errors)
    refused: list[dict[str, str]] = []

    def refuse(key: str, reader: _Reader) -> None:
        refused.append({"key": key, "reason": "; ".join(reader.errors)})

    gauges: list[SeedGauge] = []
    for index, item in enumerate(payload["gauges"]):
        path, reader = f"gauges[{index}]", _Reader()
        if not isinstance(item, Mapping):
            reader.fail(path, "нужен объект")
            refuse(path, reader)
            continue
        awg = reader.awg(f"{path}.awg", reader.get(item, "awg", path))
        section = reader.number(f"{path}.section_mm2", reader.get(item, "section_mm2", path))
        diameter = reader.sourced(item, "conductor_dia_mm", path, "positive")
        source = reader.text(f"{path}.source", reader.get(item, "source", path))
        key = (f"{awg} AWG · {shown(section)} мм²" if awg else f"{shown(section)} мм²") if section is not None else path
        if section is not None and any(other.section_mm2 == section or (awg and other.awg == awg) for other in gauges):
            reader.fail(path, "такой размер уже есть в файле")
        if reader.errors:
            refuse(key, reader)
        else:
            gauges.append(SeedGauge(awg, section, diameter, source))

    series: list[SeedSeries] = []
    marks: set[str] = set()
    for index, item in enumerate(payload["series"]):
        path, reader = f"series[{index}]", _Reader()
        if not isinstance(item, Mapping):
            reader.fail(path, "нужен объект")
            refuse(path, reader)
            continue
        name = reader.text(f"{path}.key", reader.get(item, "key", path))
        aliases = item.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(alias, str) for alias in aliases):
            reader.fail(f"{path}.aliases", "нужен список строк")
            aliases = []
        key = next((found for found in map(series_of, [name, *aliases]) if found), None) if name else None
        if name and key is None:
            reader.fail(f"{path}.key", f"«{name}» — не марка из базы монтажных проводов")
        elif key and any(other.key == key for other in series):
            reader.fail(f"{path}.key", f"серия {key} уже есть в файле")
        common = {field_name: reader.sourced(item, field_name, path, kind) for field_name, kind in (
            ("standard", "text"), ("conductor_material", "text"), ("insulation_material", "text"),
            ("voltage_v", "positive_int"), ("temp_min_c", "signed_int"), ("temp_max_c", "signed_int"), ("colors", "colors"),
        )}
        raw_sizes = reader.get(item, "sizes", path)
        if not isinstance(raw_sizes, list):
            reader.fail(f"{path}.sizes", "нужен список")
            raw_sizes = []
        if reader.errors:  # the series is refused, and every size of it with the reason
            keys = [str(size.get("mark") or "").strip() for size in raw_sizes if isinstance(size, Mapping)]
            for size_key in [key for key in keys if key] or [name or path]:
                refuse(size_key, reader)
            continue
        sizes: list[SeedSize] = []
        for number, size in enumerate(raw_sizes):
            size_path, size_reader = f"{path}.sizes[{number}]", _Reader()
            if not isinstance(size, Mapping):
                size_reader.fail(size_path, "нужен объект")
                refuse(size_path, size_reader)
                continue
            mark = size_reader.text(f"{size_path}.mark", size_reader.get(size, "mark", size_path))
            awg = size_reader.awg(f"{size_path}.awg", size_reader.get(size, "awg", size_path))
            section = size_reader.number(f"{size_path}.section_mm2", size_reader.get(size, "section_mm2", size_path))
            own = {field_name: size_reader.sourced(size, field_name, size_path, kind, required=False) for field_name, kind in (
                ("voltage_v", "positive_int"), ("temp_min_c", "signed_int"), ("temp_max_c", "signed_int"), ("colors", "colors"),
            )}
            values = {field_name: own[field_name] or common[field_name] for field_name in own}
            parts = [size_reader.sourced(size, field_name, size_path, kind) for field_name, kind in (
                ("strands", "text"), ("conductor_dia_mm", "positive"), ("insulation_thickness_mm", "positive"),
                ("outer_dia_mm", "positive"),
            )]
            low, high = values["temp_min_c"], values["temp_max_c"]
            if low is not None and high is not None and low.value >= high.value:
                size_reader.fail(size_path, "температура «от» должна быть ниже «до»")
            if mark and series_of(mark) != key:
                size_reader.fail(f"{size_path}.mark", f"«{mark}» — не марка серии {key}")
            if mark and cable_key(mark) in marks:
                size_reader.fail(f"{size_path}.mark", f"«{mark}» уже есть в файле")
            if any((awg and awg == other.awg) or (section is not None and section == other.section_mm2) for other in sizes):
                size_reader.fail(size_path, "такой размер серии уже есть в файле")
            if size_reader.errors:
                refuse(mark or size_path, size_reader)
                continue
            marks.add(cable_key(mark))
            sizes.append(SeedSize(mark, awg, section, *parts, values["voltage_v"], values["temp_min_c"],
                                  values["temp_max_c"], values["colors"]))
        series.append(SeedSeries(key, common["standard"], common["conductor_material"], common["insulation_material"],
                                 tuple(sizes)))
    return HookupSeed(tuple(gauges), tuple(series), tuple(refused))


# --- import ---

@dataclass
class ImportReport:
    """The shape of the shared bulk import report: created / updated (what → [old, new]) / unchanged / refused, key =
    the БД.ПРОВ mark; plus the size table and the marks the база монтажных sends from монтажные to «прочие»."""
    dry_run: bool
    fill_empty: bool = False
    created: list[str] = field(default_factory=list)
    updated: list[dict] = field(default_factory=list)  # [{"key": mark, "changes": {what: [old, new]}}]
    unchanged: int = 0
    refused: list[dict] = field(default_factory=list)  # [{"key", "reason"}]
    moved_out_of_montage: list[str] = field(default_factory=list)
    gauges_added: list[str] = field(default_factory=list)
    gauge_mismatches: list[str] = field(default_factory=list)  # reported only, the size table is not changed
    gauges_in_file: int = 0
    sizes_in_file: int = 0
    rows_matched: int = 0
    hookups_created: int = 0
    hookups_updated: int = 0
    archived_rows: list[str] = field(default_factory=list)  # archived colours the mark's cells went to

    @property
    def changed(self) -> int:
        return len(self.gauges_added) + len(self.created) + len(self.updated)

    def counts(self) -> dict[str, int]:
        return {"gauges_in_file": self.gauges_in_file, "gauges_added": len(self.gauges_added),
                "gauge_mismatches": len(self.gauge_mismatches), "sizes_in_file": self.sizes_in_file,
                "rows_matched": self.rows_matched, "created": len(self.created), "updated": len(self.updated),
                "unchanged": self.unchanged, "refused": len(self.refused), "hookups_created": self.hookups_created,
                "hookups_updated": self.hookups_updated, "moved_out_of_montage": len(self.moved_out_of_montage)}

    def as_dict(self) -> dict:
        return {"dry_run": self.dry_run, "fill_empty": self.fill_empty, "created": list(self.created),
                "updated": [{"key": item["key"], "changes": dict(item["changes"])} for item in self.updated],
                "unchanged": self.unchanged, "refused": [dict(item) for item in self.refused],
                "moved_out_of_montage": list(self.moved_out_of_montage), "gauges_added": list(self.gauges_added),
                "gauge_mismatches": list(self.gauge_mismatches), "counts": self.counts(),
                **({"archived_rows": list(self.archived_rows)} if self.archived_rows else {})}

    def changes_of(self, key: str) -> dict:
        entry = next((item for item in self.updated if item["key"] == key), None)
        if entry is None:
            entry = {"key": key, "changes": {}}
            self.updated.append(entry)
        return entry["changes"]


_HOOKUP_LABELS = (
    ("series", "серия"), ("gauge_id", "сечение"), ("insulation", "изоляция"), ("outer_d_mm", "Ø наружный, мм"),
    ("voltage_v", "напряжение, В"), ("temp_min_c", "темп. от, °C"), ("temp_max_c", "темп. до, °C"),
    ("conductor_material", "материал жилы"), ("insulation_thickness_mm", "толщина изоляции, мм"),
)


def _value_text(value: object, gauges: Mapping) -> str:
    if value is None:
        return ""
    if isinstance(value, UUID):
        return gauges[value].label if value in gauges else str(value)
    return shown(value) if isinstance(value, (Decimal, int)) and not isinstance(value, bool) else str(value)


FILL_EMPTY_NO_GAUGE = "только пустые ячейки: размера нет в таблице сечений — не добавлен"
FILL_EMPTY_NO_ROW = "только пустые ячейки: строки этого размера в БД.ПРОВ нет — не создана"
FILL_EMPTY_COLOR_ROWS = "только пустые ячейки: цвета монтажного провода — свои строки, их этот режим не создаёт"


def _gauge_step(seed: HookupSeed, uow: UnitOfWork, report: ImportReport) -> list[WireGauge]:
    gauges = uow.cable_structure.gauges()
    report.gauges_in_file = len(seed.gauges)
    for item in seed.gauges:
        label = f"{item.awg} AWG · {shown(item.section_mm2)} мм²" if item.awg else f"{shown(item.section_mm2)} мм²"
        by_awg = next((gauge for gauge in gauges if item.awg and gauge.awg == item.awg), None)
        by_section = next((gauge for gauge in gauges if gauge.section_mm2 == item.section_mm2), None)
        diameter = item.conductor_d_mm.value if item.conductor_d_mm else None
        found = by_awg or by_section
        if found is None and report.fill_empty:
            report.refused.append({"key": label, "reason": FILL_EMPTY_NO_GAUGE})
            continue
        if found is None:
            gauge = WireGauge.create(awg=item.awg or "", section_mm2=item.section_mm2, conductor_d_mm=diameter or "",
                                     position=max((gauge.position for gauge in gauges), default=-1) + 1)
            validate_gauges([*gauges, gauge])
            uow.cable_structure.save_gauge(gauge)
            _sync_gost_awg(uow, None, gauge)
            gauges.append(gauge)
            report.gauges_added.append(label)
            continue
        differs = []
        if item.awg and found.awg != item.awg:
            differs.append(f"в таблице AWG {found.awg or '—'}")
        if found.section_mm2 != item.section_mm2:
            differs.append(f"в таблице {shown(found.section_mm2)} мм²")
        if diameter is not None and found.conductor_d_mm != diameter:
            differs.append(f"Ø жилы в таблице {shown(found.conductor_d_mm) or '—'}, в файле {shown(diameter)}")
        if differs:
            report.gauge_mismatches.append(f"{label}: " + "; ".join(differs))
    return gauges


def _size_gauge(size: SeedSize, gauges: list[WireGauge]) -> WireGauge | None:
    if size.awg:
        by_awg = next((gauge for gauge in gauges if gauge.awg == size.awg), None)
        if by_awg is not None:
            return by_awg
    return next((gauge for gauge in gauges if gauge.section_mm2 == size.section_mm2), None)


def _merged_sources(cell: str, sources: list[str]) -> str:
    text = str(cell or "").strip()
    fresh = []
    for source in sources:
        if source not in text and source not in fresh:
            fresh.append(source)
    return _SOURCE_SEPARATOR.join(part for part in [text, *fresh] if part)


def _cells(fields: Mapping[str, str], series: SeedSeries, size: SeedSize, *, fill_empty: bool = False,
           colors_as_rows: bool = False) -> dict[str, str]:
    """БД.ПРОВ cells to write: only the values the file gives, only where the cell means something else («48 (ном.)
    / 1000 (испыт.)» is 48 V and stays as typed). Sources the cell does not name yet are appended. `fill_empty`: only
    blank cells; «Источник данных» only when blank, with the sources of the cells filled now."""
    def cell(name: str) -> str:
        return str(fields.get(name) or "").strip()

    def open_(name: str) -> bool:
        return not (fill_empty and cell(name))

    given_by_cell = {STANDARD_FIELD: series.standard, STRANDS_FIELD: size.strands, COLORS_FIELD: size.colors,
                     INSULATION_FIELD: series.insulation_material, OUTER_FIELD: size.outer_dia_mm,
                     VOLTAGE_FIELD: size.voltage_v, TEMP_MIN_FIELD: size.temp_min_c, TEMP_MAX_FIELD: size.temp_max_c}
    wanted: dict[str, str] = {}
    # a монтажный row has one colour of its own (`_color_rows` adds the others as rows), no «Цвета» list
    listed = (STANDARD_FIELD, STRANDS_FIELD, INSULATION_FIELD) if colors_as_rows else \
        (STANDARD_FIELD, STRANDS_FIELD, COLORS_FIELD, INSULATION_FIELD)
    for name in listed:
        given = given_by_cell[name]
        if given is not None and cell(name) != given.value and open_(name):
            wanted[name] = str(given.value)
    if size.outer_dia_mm is not None and decimal_or_none(cell(OUTER_FIELD)) != size.outer_dia_mm.value and open_(OUTER_FIELD):
        wanted[OUTER_FIELD] = shown(size.outer_dia_mm.value)
    for name in (VOLTAGE_FIELD, TEMP_MIN_FIELD, TEMP_MAX_FIELD):
        given = given_by_cell[name]
        if given is not None and leading_int(cell(name)) != given.value and open_(name):
            wanted[name] = shown(given.value)
    if fill_empty:
        if wanted and not cell(SOURCE_FIELD):
            wanted[SOURCE_FIELD] = _merged_sources("", [given_by_cell[name].source for name in wanted])
        return wanted
    sources = [given.source for given in (
        series.standard, series.conductor_material, series.insulation_material, size.strands, size.conductor_dia_mm,
        size.insulation_thickness_mm, size.outer_dia_mm, size.voltage_v, size.temp_min_c, size.temp_max_c, size.colors,
    ) if given is not None]
    merged = _merged_sources(cell(SOURCE_FIELD), sources)
    if merged != cell(SOURCE_FIELD):
        wanted[SOURCE_FIELD] = merged
    return wanted


def _hookup(mark: str, base: HookupWire | None, parsed, gauge: WireGauge, series: SeedSeries, size: SeedSize, *,
            fill_empty: bool = False) -> HookupWire:
    """The structure: what is stored (or, not structured yet, what the row says), the file's values over it;
    `fill_empty` — the file's values only where nothing is known, the stored series and size kept."""
    def given(value: Sourced | None, current):
        if value is None or (fill_empty and current not in (None, "")):
            return current
        return value.value

    keep = fill_empty and base is not None
    return HookupWire.create(
        id=base.id if base else None, mark=mark, series=base.series if keep else series.key,
        gauge_id=base.gauge_id if keep else gauge.id,
        insulation=given(series.insulation_material, base.insulation if base else parsed.insulation),
        outer_d_mm=given(size.outer_dia_mm, base.outer_d_mm if base else parsed.outer_d_mm),
        voltage_v=given(size.voltage_v, base.voltage_v if base else parsed.voltage_v),
        temp_min_c=given(size.temp_min_c, base.temp_min_c if base else parsed.temp_min_c),
        temp_max_c=given(size.temp_max_c, base.temp_max_c if base else parsed.temp_max_c),
        conductor_material=given(series.conductor_material, base.conductor_material if base else ""),
        insulation_thickness_mm=given(size.insulation_thickness_mm, base.insulation_thickness_mm if base else None),
    )


def import_hookups(uow: UnitOfWork, payload: object, actor: Actor, now: datetime, *, dry_run: bool = False,
                   source: str = "api", fill_empty: bool = False) -> ImportReport:
    """The база монтажных проводов from its parsed file (see the module doc). A file that is not the format is refused
    whole before anything is read (`HookupSeedError`); a bad row is refused with its reason and the rest applies; a
    dry run reports the same and writes nothing. Never deletes, never renames. One audit event per run that changes
    something (`source` — who loads: erp | api | warehouse); a run that changes nothing leaves no event.
    `fill_empty` — only empty cells, no new sizes or rows, no step 3 (module doc)."""
    check_source(source)
    seed = hookup_seed(payload)
    report = ImportReport(dry_run=dry_run, fill_empty=fill_empty, sizes_in_file=seed.sizes,
                          refused=[dict(item) for item in seed.refused])
    with uow:
        records = list(uow.tech_operations.list(tab=CABLE_TABS, query="", limit=40_000))
        uow.tech_operations.locking = not dry_run
        if getattr(uow.tech_operations, "locks", False):
            # which rows the file changes is known only on the way: the wires of its series, taken at once, then read again
            named = {series.key for series in seed.series}
            held = [record for record in records if hookup_series(cable_mark(record)) in named]
            hold_records(uow, [record.id for record in held])
            if not fill_empty:  # it may add a mark or a colour: the lock «Сохранить запись» of that mark takes
                uow.tech_operations.wait_briefly()
                lock_new_identities(uow, TechOperationTab.WIRE, [
                    {"Марка": mark} for mark in (*(size.mark for series in seed.series for size in series.sizes),
                                                 *(cable_mark(record) for record in held))])
            records = list(uow.tech_operations.list(tab=CABLE_TABS, query="", limit=40_000))
        gauges = _gauge_step(seed, uow, report)  # after the rows: the order every other writer takes them in
        by_id = {gauge.id: gauge for gauge in gauges}
        shelved = archived_record_reasons(uow)
        diameters = uow.tech_operations.list(tab=TechOperationTab.KAB_COAX, query="", limit=10_000)
        dia_keys = frozenset(diameter_index(diameters))
        overrides = cable_overrides(uow.references.list())
        hookups = {wire.mark_key: wire for wire in uow.cable_structure.hookups()}

        index: dict[tuple[str, UUID], list[TechOperationRecord]] = {}
        for record in records:
            mark = cable_mark(record)
            key = cable_key(mark)
            if not key:
                continue
            if not fill_empty and key not in overrides and left_hookups(record.fields, mark, dia_keys):
                report.moved_out_of_montage.append(mark)
            series = hookup_series(mark)
            if series is None:
                continue
            stored = hookups.get(key)
            gauge = by_id.get(stored.gauge_id) if stored else parse_hookup(mark, record.fields, gauges).gauge
            if gauge is not None:
                index.setdefault((series, gauge.id), []).append(record)
        known_keys = {cable_key(cable_mark(record)) for record in records}
        # mark × colour → the mark as written, of every монтажный row, the archived and the ones this load adds among them: the file finds its rows by
        # series and size, a row it cannot see («АУД 0.5» beside «АУД 0,5») still has its colour — the base takes no second one
        taken = {wire_twin_key(record.fields, cable_mark(record)): cable_mark(record) for record in records if record.cable_kind == CableKind.WIRE.value}

        for series in seed.series:
            for size in series.sizes:
                gauge = _size_gauge(size, gauges)
                if gauge is None:
                    report.refused.append({"key": size.mark, "reason": "размера нет в таблице сечений"})
                    continue
                matched = index.get((series.key, gauge.id), [])
                if not matched:
                    if cable_key(size.mark) in known_keys:
                        report.refused.append({"key": size.mark,
                                               "reason": "в БД.ПРОВ есть строка с этой маркой другого размера"})
                        continue
                    if fill_empty:
                        report.refused.append({"key": size.mark, "reason": FILL_EMPTY_NO_ROW})
                        continue
                    if there := next((mark for (key, _color), mark in taken.items() if key == cable_twin_key(size.mark)), ""):
                        report.refused.append({"key": size.mark, "reason": f"в «Монтажных проводах» есть «{there}» — та же марка в другом написании, вторую не создаю"})
                        continue
                    _create(series, size, gauge, by_id, uow, now, report, taken)
                    continue
                # «В архив» (L15b): the file neither writes an archived wire nor adds a second row of its mark × colour
                colours = {cable_key(cable_mark(record)): set() for record in matched}
                for record in matched:
                    if record.id in shelved:
                        colours[cable_key(cable_mark(record))].add(color_key(record.fields.get(WIRE_COLOR_FIELD)))
                resting = {record.id: record for record in matched if record.id in shelved}
                matched = [record for record in matched if record.id not in shelved]
                if not matched:
                    report.refused.append({"key": size.mark, "reason": ARCHIVED_REASON})
                    continue
                done: set[str] = set()
                for record in matched:
                    cells = _update(record, series, size, gauge, by_id, hookups, overrides, done, uow, now, report)
                    _archived_colours_follow(record, cells, resting, uow, report)
                marks: dict[str, list[UUID]] = {}
                for record in matched:
                    if record.cable_kind == CableKind.WIRE.value:
                        marks.setdefault(cable_key(cable_mark(record)), []).append(record.id)
                for mark, ids in marks.items():
                    _color_rows([uow.tech_operations.get(record_id) for record_id in ids], size, uow, report, taken, colours[mark])

        if report.changed or report.hookups_created or report.hookups_updated:
            _audit("references.hookup_wires_imported", actor, now,
                   {**report.counts(), "dry_run": dry_run, "source": source, "fill_empty": fill_empty,
                    **({"archived_rows": report.archived_rows[:AUDIT_KEYS_MAX]} if report.archived_rows else {})}, uow)
            if not dry_run:
                uow.commit()
    return report


def _update(record: TechOperationRecord, series: SeedSeries, size: SeedSize, gauge: WireGauge, by_id: Mapping,
            hookups: dict[str, HookupWire], overrides: Mapping[str, CableKind], done: set[str], uow: UnitOfWork,
            now: datetime, report: ImportReport) -> dict[str, str]:
    """→ the cells of the row the file has changed."""
    mark = cable_mark(record)
    key = cable_key(mark)
    if overrides.get(key) not in (None, CableKind.WIRE):
        report.refused.append({"key": mark, "reason": "перенесён вручную в другой список — не тронут"})
        return {}
    report.rows_matched += 1
    changes: dict[str, list[str]] = {}
    if key not in done:  # twins of one mark share one structure
        done.add(key)
        stored = hookups.get(key)
        wire = _hookup(mark, stored, parse_hookup(mark, record.fields, list(by_id.values())), gauge, series, size,
                       fill_empty=report.fill_empty)
        for name, label in _HOOKUP_LABELS:
            old = getattr(stored, name) if stored else None
            new_text = _value_text(getattr(wire, name), by_id)
            if (stored is not None and old != getattr(wire, name)) or (stored is None and new_text):
                changes[f"структура: {label}"] = [_value_text(old, by_id), new_text]
        if stored is None or changes:
            uow.cable_structure.save_hookup(wire, now)
            hookups[key] = wire
            if stored is None:
                report.hookups_created += 1
            else:
                report.hookups_updated += 1
    cells = _cells(record.fields, series, size, fill_empty=report.fill_empty,
                   colors_as_rows=record.cable_kind == CableKind.WIRE.value)
    if cells:
        changes.update({name: [str(record.fields.get(name) or ""), value] for name, value in cells.items()})
        updated = replace(record, fields={**record.fields, **cells}, edited_in_erp=True)
        uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))
    if changes:
        report.changes_of(mark).update(changes)
    else:
        report.unchanged += 1
    return cells


def _archived_colours_follow(record: TechOperationRecord, cells: Mapping[str, str],
                             resting: dict[UUID, TechOperationRecord], uow: UnitOfWork, report: ImportReport) -> None:
    """The mark's cells the file has just written into an active colour go to its archived colours too (`resting`, kept
    up to date): no row of the file can write them, and a card that names one still reads it."""
    shared = {name: value for name, value in cells.items() if name not in WIRE_ROW_OWN}
    if not shared or record.cable_kind != CableKind.WIRE.value:
        return
    for row in list(resting.values()):
        if (row.cable_kind != CableKind.WIRE.value or cable_key(cable_mark(row)) != cable_key(cable_mark(record))
                or all(row.fields.get(name, "") == value for name, value in shared.items())):
            continue
        moved = replace(row, fields={**row.fields, **shared}, edited_in_erp=True)
        resting[row.id] = replace(moved, normalized_search=_search_text(moved))
        uow.tech_operations.save(resting[row.id])
        name = row_name(row)
        if name not in report.archived_rows:
            report.archived_rows.append(name)


def _create(series: SeedSeries, size: SeedSize, gauge: WireGauge, by_id: Mapping, uow: UnitOfWork, now: datetime,
            report: ImportReport, taken: dict[tuple[str, str], str]) -> None:
    """A size no БД.ПРОВ row has: a new row (edited in ERP — a mirror reload keeps it) in its list (the rule — a single
    core of a series of the база is монтажный) with that list's columns, and its structure."""
    fields = {"Марка": size.mark, TYPE_FIELD: "монтажный", SECTION_FIELD: shown(size.section_mm2),
              AWG_FIELD: size.awg or gauge.awg or "", CORES_FIELD: "1"}
    fields.update(_cells(fields, series, size))
    kind = _kind_rule(uow)(fields, size.mark)
    # a монтажный wire: one row per colour of the size (owner 20.10.2026: «каждый цвет своя строка»)
    for variant in wire_color_rows(fields) if kind == CableKind.WIRE else [fields]:
        record = TechOperationRecord.create(tab=TechOperationTab.WIRE, display_text=size.mark, search_text="",
                                            source_sheet="", sort_key=size.mark,
                                            fields=_wire_fields(kind, variant, uow, pad_all=True),
                                            edited_in_erp=True, cable_kind=kind.value)
        uow.tech_operations.save(record)
        if kind == CableKind.WIRE:
            taken[wire_twin_key(record.fields, size.mark)] = size.mark
    wire = _hookup(size.mark, None, parse_hookup(size.mark, fields, list(by_id.values())), gauge, series, size)
    uow.cable_structure.save_hookup(wire, now)
    report.created.append(size.mark)
    report.hookups_created += 1


def _color_rows(rows: Sequence[TechOperationRecord], size: SeedSize, uow: UnitOfWork, report: ImportReport,
                taken: dict[tuple[str, str], str], archived: Set[str] = frozenset()) -> None:
    """The colours the file gives a монтажный mark (`rows` — its rows, each one colour): a colour no row has goes into
    a row without a colour, else into a new row with the mark's values (owner 20.10.2026: «каждый цвет своя строка»).
    No row is deleted or recoloured. `fill_empty` creates no row and picks no colour for a row: the colours the mark
    lacks are only reported (`FILL_EMPTY_COLOR_ROWS`). `archived` — the colours of the mark whose row is in the archive:
    they are had, no second row. `taken` — mark × colour of the whole base (`wire_twin_key` → the mark), kept up to date: a colour a row
    of another spelling of the mark has is had too."""
    if size.colors is None or not rows:
        return
    twin = cable_twin_key(cable_mark(rows[0]))
    have = ({color_key(row.fields.get(WIRE_COLOR_FIELD)) for row in rows} | archived
            | {color for mark_key, color in taken if mark_key == twin}) - {""}
    missing = [color for color in split_colors(size.colors.value) if color_key(color) not in have]
    empty = [row for row in rows if not color_key(row.fields.get(WIRE_COLOR_FIELD))]
    mark = cable_mark(rows[0])
    if report.fill_empty:
        if missing:
            report.refused.append({"key": mark, "reason": FILL_EMPTY_COLOR_ROWS})
        return
    for color in missing:
        taken[(twin, color_key(color))] = mark
        if empty:
            row = empty.pop(0)
            updated = replace(row, fields={**row.fields, WIRE_COLOR_FIELD: color}, edited_in_erp=True)
            uow.tech_operations.save(replace(updated, normalized_search=_search_text(updated)))
            report.changes_of(mark)[f"{WIRE_COLOR_FIELD} строки без цвета"] = ["", color]
            continue
        base = rows[0]  # the mark's values; the seller's offer of another colour is not this colour's
        offer = WIRE_ROW_OWN - {"Марка", WIRE_COLOR_FIELD, SOURCE_FIELD}
        fields = {name: "" if name in offer else value for name, value in base.fields.items()}
        copy = TechOperationRecord.create(
            tab=base.tab, display_text=base.display_text, search_text="", source_sheet=base.source_sheet,
            sort_key=base.sort_key, fields={**fields, WIRE_COLOR_FIELD: color}, edited_in_erp=True,
            cable_kind=base.cable_kind)
        uow.tech_operations.save(copy)
        report.changes_of(mark)[f"строка цвета «{color}»"] = ["", "добавлена"]


# --- rows into a table: POST /api/references/import/<table> (owner 12.10.2026: «парсить контакты, разъёмы вручную гемор») ---

IMPORT_SOURCES = ("erp", "api", "warehouse")
IMPORT_EVENT = "references.table_imported"
_AGGREGATE = UUID("00000000-0000-0000-0000-000000000010")
AMBIGUOUS_REASON = "в таблице несколько строк с этим ключом — правьте их в «Базе данных»"
# One article, one row (L15): a loaded row whose key meets an archived record neither creates a second row nor writes the
# archived one — it is refused with these words.
ARCHIVED_REASON = "в архиве: запись с этим ключом есть, но перенесена в архив — верните её из архива в «Базе данных»"
APPEARED_REASON = "строка с этим ключом появилась, пока загрузка ждала своей очереди — повторите загрузку"
WIRE_COLOR_REASON = "у марки несколько монтажных проводов разных цветов — укажите «Цвет» строки"
GAUGE_KEY = "AWG или сечение"  # the size's key, filled from awg (else section_mm2) of the row


def check_source(source: str) -> None:
    if source not in IMPORT_SOURCES:
        raise ReferenceValidationError("Источник загрузки: " + ", ".join(IMPORT_SOURCES))


def _cell(name: str, value: Any) -> Any:
    text = clean_value(name, value)
    if text and text.startswith("="):
        raise RowRefused(f"{name}: формулы вводить нельзя")
    return text


def _folded(value: str) -> str:
    return " ".join(str(value or "").casefold().split())


# БД.ТЕР by the contact protocol v5.2 (owner 12.10.2026): the applicator, pneumatics, ОТР, «С зачисткой» and mm² are
# the technologist's — a load never writes them (and mm² is never computed from AWG); the rest is kept as the maker
# writes it, only the units are brought to the base's: pull force in N, AWG without «#», «Металл / Покрытие».
_TECHNOLOGIST_KEYS = frozenset({"terApplicator", "mm2From", "mm2To"})
_TECHNOLOGIST_COLUMN = re.compile(r"^(аппликатор|applicator|пневм|отр$|с зачисткой)|мм2|мм²|mm2|mm²")
TECHNOLOGIST_REASON = "заполняет технолог в «Базе данных» — загрузка контактов это поле не пишет"


def technologist_field(name: str) -> bool:
    return name in _TECHNOLOGIST_KEYS or bool(_TECHNOLOGIST_COLUMN.search(_folded(name)))


_PULL_FORCE = next(check for check in VALUE_CHECKS if "terPullForceMin" in check.keys)


def _ter_cell(name: str, value: Any) -> Any:
    text = _cell(name, value)
    if text is None:
        return None
    if technologist_field(name):
        raise RowRefused(f"{name}: {TECHNOLOGIST_REASON}")
    folded = _folded(name)
    if _PULL_FORCE.fields((name,)):  # its schema keys and every sheet column that fills them («Pull force min»)
        try:
            return pull_force_newtons(text)
        except PullForceUnread as found:
            mixed = " (в слове буквы двух алфавитов)" if re.search(r"[а-яё][a-z]|[a-z][а-яё]", str(found), re.IGNORECASE) else ""
            raise RowRefused(f"{name}: в «{text}» непонятно, что значит «{found}»{mixed}. Усилие — в ньютонах, кгс (kgf) или фунтах (lbf): единица у каждого своя, "
                             "диапазон — без пробелов (2–3 кгс), каждое сечение — с новой строки, пояснение — в скобках или перед числом") from None
    if name in ("awgFrom", "awgTo") or (folded.startswith(("от", "до")) and folded.endswith("awg")):
        awg = awg_text(text)  # the same rule as a record saved on screen (REFA-05)
        if awg is None:
            raise RowRefused(f"{name}: укажите {NUMBER_EXPECTED[AWG]}, а не «{text}»")
        return awg
    if name == "terMaterial" or folded.startswith("материал"):
        return normalize_material(text)
    if name == "terGender":
        gender = contact_gender(text)
        if text and not gender:
            raise RowRefused(f"terGender: Male или Female, а не «{text}»")
        return gender
    return text


class _ExistingRefusal(ImportRefusal):
    """A row refused because such a record is there: `existing` names it, as the record window's 422 does."""
    existing: dict[str, Any]


class _ReportWithExisting(RowsReport):
    refused: list[SerializeAsAny[ImportRefusal]] = Field(default_factory=list)  # `existing` of a duplicate is kept


class _Target:
    """Writes through the unit of work the import runs in; what is not committed is dropped when it closes (a dry
    run, or nothing changed), so `rollback` has nothing to do. The audit event carries the load's `source`."""

    def __init__(self, uow: UnitOfWork, source: str) -> None:
        self.uow = uow
        self.source = source

    def flush(self) -> None:
        """Writes kept until every row was seen (a map is stored once per call)."""

    def audit(self, event: AuditEvent) -> None:
        self.flush()
        written = getattr(self.uow.tech_operations, "archived_written", None) or {}
        self.uow.audit.add(replace(event, details={**event.details, "source": self.source, **archived_detail(written)}))

    def commit(self) -> None:
        self.uow.commit()

    def rollback(self) -> None:
        pass


# БД.ПРОВ: the cable list of a row (owner 20.10.2026: «у каждого своя структура»). A load may name it in «Вид кабеля»
# (the list's name, its first word or the code); without it a new row takes the list by the rule (`resolve_kind`). The
# field is no cell: it chooses the list of a new row; a row's list moves only on «Кабели и провода».
KIND_FIELD = "Вид кабеля"
_KIND_WORDS = {
    **{kind.value: kind for kind in CableKind},
    **{_label.casefold(): kind for kind, _label in CABLE_KIND_LABELS.items()},
    **{_label.split()[0].casefold(): kind for kind, _label in CABLE_KIND_LABELS.items() if _label.split()[0] != "Кабели"},
    "ethernet": CableKind.LAN,  # the list's name until 25.10.2026 and its own word («Кабели Ethernet»)
}
KIND_REASON = "«Вид кабеля»: Коаксиальные, Монтажные, Многожильные или Ethernet (coax / wire / multi / lan)"


def cable_kind_value(value: str) -> CableKind:
    kind = _KIND_WORDS.get(" ".join(str(value or "").casefold().split()))
    if kind is None:
        raise RowRefused(f"{KIND_REASON}, а не «{value}»")
    return kind


def cable_list_columns(uow: UnitOfWork, kind: str) -> tuple[str, ...]:
    """The columns of one cable list of БД.ПРОВ: the list's (`CABLE_COLUMNS`), then the owner's columns of it — without
    the ones removed 25.10.2026 (`CABLE_DROPPED`)."""
    own = cable_list_own(kind, custom_columns(cable_tab(kind), uow))
    return tuple(dict.fromkeys((*CABLE_COLUMNS[kind], *own)))


def _foreign_cells(fields: Mapping[str, Any], columns: Sequence[str], carried: Mapping[str, str]) -> list[str]:
    """Filled cells of a БД.ПРОВ load row that are no column of its list (`columns`; `carried` — the cells the row
    already has: a filled value kept from another list stays editable)."""
    allowed = set(columns) | set(carried) | {KIND_FIELD}
    return [name for name, value in fields.items() if name not in allowed and str(value or "").strip()]


def _foreign_reason(names: Sequence[str], kind: CableKind) -> str:
    removed = [name for name in names if name in CABLE_DROPPED[kind.value]]
    hint = ("убрано из списка 25.10.2026 — пишется только в существующую строку" if len(removed) == len(names)
            else "столбец своего списка добавляют кнопкой «+ Столбец»")
    return (", ".join(f"«{name}»" for name in names) + f" — не столбец списка «{CABLE_KIND_LABELS[kind]}»: "
            f"строку не записываю ({hint})")


def _prov_forms(values: tuple[str, ...]) -> tuple[tuple[str, object], ...]:
    """БД.ПРОВ: a row is its mark and, a монтажный wire, its colour (owner 20.10.2026: «каждый цвет своя строка») — a
    colour no row of the mark has is a new row. A row without a colour is first the mark's row without one (a coax or
    multicore cable, a wire with no colour), else the mark's only row; several — refused (`WIRE_COLOR_REASON`)."""
    mark, color = cable_key(values[0]), color_key(values[1] if len(values) > 1 else "")
    return (("mark", (mark, color)),) + (() if color else (("any_color", mark),))


def _prov_cell(name: str, value: Any) -> Any:
    text = _cell(name, value)
    if name == KIND_FIELD:  # empty — not given: a new row's list by the rule, a row's list as it is
        return cable_kind_value(text).value if text else None
    return text


# БД.ТЕР / БД.КОАКС / БД.ОБ / БД.ПРОВ / БД.МАТ

@dataclass(frozen=True)
class _TechTable:
    """`tab` — the base a new row goes to; `tabs` — the bases the load matches its rows in (default: `tab` alone). The
    sheet loads «ter» / «prov» match over the whole family (`domain.TERMINAL_TABS` / `CABLE_TABS`) and send a new row
    to its base by the rule (БД.ТЕР: `lugs.ter_kind_of`; БД.ПРОВ: «Вид кабеля», else `resolve_kind`); a base's own load
    («lug», «cab_coax»…) matches and creates in that base only."""
    tab: TechOperationTab
    label: str
    key_fields: tuple[str, ...]
    # Match forms of a key, strictest first: a row matches the stored rows of the first form any of them shares.
    forms: Callable[[tuple[str, ...]], tuple[tuple[str, object], ...]]
    virtual: str = ""  # a key that is the record's display text, not a field (БД.ОБ «Для базы» = baseValue)
    cell: Callable[[str, Any], Any] = _cell  # a row value as stored (БД.ТЕР: units of the base, technologist's fields)
    card_columns: tuple[str, ...] = ()  # sheet columns a load may bring before any row has them (КОАКС card, ТЕР L− note)
    optional_keys: tuple[str, ...] = ()  # key fields a row may leave empty (БД.ПРОВ «Цвет»: only a монтажный wire has one)
    index_forms: Callable[[tuple[str, ...]], tuple[tuple[str, object], ...]] | None = None  # a stored row's (default `forms`)
    family: tuple[TechOperationTab, ...] = ()

    @property
    def tabs(self) -> tuple[TechOperationTab, ...]:
        return self.family or (self.tab,)

    @property
    def cables(self) -> bool:
        return self.tab in CABLE_TABS

    @property
    def terminals(self) -> bool:
        return self.tab in TERMINAL_TABS

    @property
    def sheet_columns(self) -> bool:
        """ОБ / ТЕР / КОАКС: fields are the schema values plus the sheet's own columns; ПРОВ / МАТ: the sheet header."""
        return self.tab not in BASE_COLUMNS

    def schema_fields(self) -> tuple[str, ...]:
        if not self.sheet_columns:
            return BASE_COLUMNS[self.tab]
        fields = _TECH_SCHEMA[self.tab.value][0]
        derived = sorted(schema_keys(self.tab.value) - {item.key for item in fields})
        stored = tuple(item.key for item in fields if item.store or item.key == self.virtual)
        return stored + tuple(derived)


def _ter_forms(values: tuple[str, ...]) -> tuple[tuple[str, object], ...]:
    # An article of a load: exact, then by the key of a card (`technology._article_key`): without spaces . / ( ) _ -, but a fraction stays one — «НВИ 2.5-4»
    # writes nothing into «НВИ 25-4». A stored row is found by its REEL article or by its BAG one (`_TechTarget` indexes both). «2,5» does not write into
    # «2.5» — and adds no second row beside it (`_twin_reason`).
    article = values[0]
    normalized = _article_key(article)
    return (("exact", article.casefold().strip()),) + ((("normalized", normalized),) if len(normalized) >= 3 else ())


# The coax connector card (owner 13.10.2026, the 311 connectors of gsm-repiteri.ru): БД.КОАКС sheet columns a load may
# bring before any row has them. «Тип пина» / «Тип экрана» are the sheet's own (the generator reads them); the site's
# words for the pin and the shield go to «Центральный контакт» / «Крепление экрана». «КСВ» — по карточке поставщика
# (владелец 19.10.2026). A card column is edited in a cell of any row, even one that does not carry it yet.
COAX_CARD_COLUMNS = (
    "Тип пина", "Тип экрана", "Серия", "Пол", "Полярность", "Исполнение", "Монтаж", "Центральный контакт",
    "Крепление экрана", "Волновое сопротивление, Ом", "Частота до, ГГц", "КСВ", "Материал корпуса", "Покрытие", "Габариты",
    "Наименование", "Ссылка", "Примечание", "Источник данных", "Артикул поставщика",
    # owner 01.12.2026: the connector's VSWR by band from the maker's sheet (or an analog's), `coax_vswr_bands`
    "КСВН по полосам", "КСВН по полосам, источник",
    # 03.12.2026: the connector's insertion loss from its maker's document (`coax_vswr.insertion_loss_spec`)
    "Вносимые потери", "Вносимые потери, источник",
)

# БД.ТЕР columns a load may bring before any row has them: the note on where a terminal's L− came from (owner
# 13.10.2026, «попробуй на первое время заполнить сам L-» — data/terminals/ter-lminus.json marks its estimates there).
TER_CARD_COLUMNS = ("Источник L-",)

def _ter_table(tab: TechOperationTab, label: str, family: tuple[TechOperationTab, ...] = ()) -> _TechTable:
    return _TechTable(tab, label, ("terArticle",), _ter_forms, cell=_ter_cell, card_columns=TER_CARD_COLUMNS,
                      family=family)


def _cable_table(tab: TechOperationTab, label: str, family: tuple[TechOperationTab, ...] = ()) -> _TechTable:
    return _TechTable(tab, label, ("Марка", WIRE_COLOR_FIELD), lambda values: _prov_forms(values), cell=_prov_cell,
                      optional_keys=(WIRE_COLOR_FIELD,),
                      index_forms=lambda values: (*_prov_forms(values)[:1], ("any_color", cable_key(values[0]))),
                      family=family)


TECH_TABLES: dict[str, _TechTable] = {
    "ter": _ter_table(TechOperationTab.TERMINAL, "БД.ТЕР — контакты, терминалы и разъёмы",
                      TERMINAL_TABS),
    "lug": _ter_table(TechOperationTab.LUG, "Наконечники"),
    "coax": _TechTable(TechOperationTab.COAX, "БД.КОАКС — коаксиальные разъёмы", ("coaxArticle", "coaxWire"),
                       lambda values: (("pair", (_folded(values[0]), cable_key(values[1]))),),
                       card_columns=COAX_CARD_COLUMNS),
    "prov": _cable_table(TechOperationTab.WIRE, "БД.ПРОВ — кабели и провода",
                         CABLE_TABS),
    "cab_coax": _cable_table(TechOperationTab.CAB_COAX, "Коаксиальные кабели"),
    "cab_multi": _cable_table(TechOperationTab.CAB_MULTI, "Многожильные кабели"),
    "cab_lan": _cable_table(TechOperationTab.CAB_LAN, "Кабели Ethernet"),
    "mat": _TechTable(TechOperationTab.MATERIAL, "БД.МАТ — материалы", ("Наименование",),
                      lambda values: (("name", _folded(values[0])),), family=MATERIAL_TABS),
    "heat_shrink": _TechTable(TechOperationTab.HEAT_SHRINK, "Термоусадка", ("Наименование",),
                      lambda values: (("name", _folded(values[0])),), family=MATERIAL_TABS),
    "cov": _TechTable(TechOperationTab.COVERING, "Оболочки", ("Наименование",),
                      lambda values: (("name", _folded(values[0])),), family=MATERIAL_TABS),
    "ob": _TechTable(TechOperationTab.EQUIPMENT, "БД.ОБ — станки и оборудование", ("equipmentKey",),
                     lambda values: (("unit", values[0]),), virtual="baseValue", family=EQUIPMENT_TABS),
}


for _tab in EQUIPMENT_TABS[1:]:
    TECH_TABLES[_tab.value] = replace(TECH_TABLES["ob"], tab=_tab, label=CATALOG_TYPES[_tab.value])


def _sheet_columns(table: _TechTable, records: Sequence[TechOperationRecord]) -> list[str]:
    if table.tab in EQUIPMENT_TABS:
        records = [record for record in records if record.tab == table.tab]
    if not table.sheet_columns:
        return list(BASE_COLUMNS[table.tab])
    keys = schema_keys(table.tab.value)
    coax = table.tab == TechOperationTab.COAX  # the cable's D1–D3 are no column of a connector row (owner 16.10.2026)
    return list(dict.fromkeys([*(name for record in records for name in record.fields
                                 if name not in keys and not (coax and is_coax_cable_column(name))),
                               *table.card_columns]))


def _load_fields(spec: _TechTable, records: Sequence[TechOperationRecord], uow: UnitOfWork) -> list[str]:
    """Every field a load of the table accepts. A cable load: the sheet columns, the owner's columns (of every cable
    base for the БД.ПРОВ load, of the base for its own) and «Вид кабеля»; which of them a row may fill is its base's
    business (`_TechTarget`)."""
    fields = [*spec.schema_fields(), *_sheet_columns(spec, records)]
    if spec.tab in EQUIPMENT_TABS:
        fields += ["equipmentKey", "inventoryNumber", "Тип", "Наименование", "Наменование", *EXTRA_KEYS,
                   *CATALOG_COLUMNS[spec.tab.value],
                   *custom_columns(spec.tab, uow)]
    if spec.cables:
        fields += [*(cable_custom_columns(uow) if spec.family else custom_columns(spec.tab, uow)), KIND_FIELD]
        # «Цвета жил» (10.12.2026) is a column of the многожильные only, not of the old БД.ПРОВ header: a load takes it
        # too; a row of another list is refused by its list's columns (`_TechTarget`), the value by `core_colors`.
        fields.append(CORE_COLORS_FIELD)
    if spec.tab in MATERIAL_TABS:
        # A legacy БД.МАТ load can update a moved row, including its existing payload.
        # A catalog's schema and new custom columns remain independent of its siblings.
        tabs = MATERIAL_TABS if spec.tab == TechOperationTab.MATERIAL else (spec.tab,)
        fields += [name for tab in tabs for name in custom_columns(tab, uow)]
        fields += [name for record in records if record.tab in tabs for name in record.fields]
    return list(dict.fromkeys(fields))


def _schema_values(tab: str, fields: Mapping[str, str]) -> dict[str, str]:
    schema_fields = _TECH_SCHEMA[tab][0]
    keys = schema_keys(tab)
    columns = [name for name in fields if name not in keys]
    resolved = _resolve_schema(schema_fields, columns)
    return {item.key: str((fields[columns[resolved[item.key]]] if resolved[item.key] >= 0 else fields.get(item.key)) or "")
            .strip() for item in schema_fields}


def _twin_reason(twin: TerminalTwin, table: _TechTable) -> str:
    """Why a row of a load is not written: a part of it has a row already (`terminal_article_keys`). The file finds its row by the REEL article alone: only that
    one is worth writing another way — and only where another spelling would find the row (`table` — the bases the load reads)."""
    if not twin.row:  # another writer has added it this very moment
        return f"артикул BAG «{twin.article}» только что записали другой строкой — повторите загрузку" if twin.bag else APPEARED_REASON
    if twin.bag:
        return f"артикул BAG «{twin.article}» уже есть в базе — {twin.place}: " + (
            "у детали одна действующая строка" if twin.archived is None else "запись в архиве, верните её из архива в «Базе данных»")
    if twin.archived is not None:
        return ARCHIVED_REASON
    found = twin.row_bag or twin.row
    if twin.table and not table.family or _article_key(twin.article) == _article_key(found):
        return f"в базе есть {twin.place} — вторую строку не создаю"
    return f"в базе есть «{found}»" + (f" (артикул BAG строки «{twin.row}»)" if twin.row_bag else "") + " — напишите артикул так же"


class _TechTarget(_Target):
    def __init__(self, uow: UnitOfWork, source: str, table: _TechTable, records: Sequence[TechOperationRecord],
                 key_values: Mapping[str, tuple[str, ...]], now: datetime) -> None:
        super().__init__(uow, source)
        self.table, self.key_values, self.now = table, key_values, now
        self.columns = _sheet_columns(table, records)
        self.records = records  # the base as read before the load took its rows (`begin`), the archived among them
        self.changed_meanwhile: set[str] = set()
        self.index = self._indexed(records)
        self.matched: dict[str, TechOperationRecord] = {}
        self.shelved = archived_record_reasons(uow)  # record id → reason of the archived records
        self.archived: set[str] = set()  # the loaded keys that met an archived record
        self.shelved_rows: dict[str, TechOperationRecord] = {}  # such a key → that record, named by its refusal
        # duplicate key → (the words of the refusal, the record): the base of the added rows, read once (`_refuse_twin`)
        self.twins: dict[str, tuple[str, TechOperationRecord]] | None = None
        # mark × colour → the монтажный row that has it, with the rows this load adds (`_check_wire_row`)
        self.wires: dict[tuple[str, str], TechOperationRecord] | None = None
        self.ambiguous: set[str] = set()
        self.duplicates: set[str] = set()
        self.created: set[tuple[str, object]] = set()
        self.there: dict[tuple[str, str], ExistingRecord] = {}  # (key, reason) of a refused duplicate → the row there
        self.new_ids: set[UUID] = set()  # the rows this load adds: in a preview they are in no base
        self._kind_of = None  # БД.ПРОВ: (fields, mark) → the list of a new row, read once on the first create
        self._list_columns: dict[CableKind, tuple[str, ...]] = {}  # БД.ПРОВ: the columns of each list, read once

    def _indexed(self, records: Sequence[TechOperationRecord]) -> dict[tuple[str, object], list[TechOperationRecord]]:
        """Key form → the records found by it."""
        table = self.table
        index: dict[tuple[str, object], list[TechOperationRecord]] = {}
        for record in records:
            values = tuple(str(self._current(record).get(name) or "") for name in table.key_fields)
            keyed = [values] if all(value for name, value in zip(table.key_fields, values)
                                    if name not in table.optional_keys) else []
            if table.terminals:  # the same terminal in BAG packaging is the same row
                bag = str(record.fields.get("terArticleBag") or terminal_card_fields(record.fields).get("terArticleBag")
                          or "")
                keyed += [(bag,)] if bag.strip() else []
            if table.tab in EQUIPMENT_TABS:
                keyed = [("id:" + str(record.id),)]
                if record.mirror_key:
                    keyed.append(("mirror:" + record.mirror_key,))
                number = "".join(str(record.fields.get("Инв. номер") or "").split()).casefold()
                if number:
                    keyed.append(("inventory:" + number,))
            for key_values_of_row in keyed:
                for form in (table.index_forms or table.forms)(key_values_of_row):
                    rows = index.setdefault(form, [])
                    if all(item.id != record.id for item in rows):
                        rows.append(record)
        return index

    def _match(self, key: str, index: Mapping[tuple[str, object], list[TechOperationRecord]],
               ) -> tuple[list[TechOperationRecord], TechOperationRecord | None]:
        """(the active records of a loaded key, an archived one that has it). «В архив» (L15b): the first spelling an ACTIVE
        record has decides («43030-0001» archived, «430300001» active — the active one); a key only archived records
        have is refused «в архиве» (no second row, the archived one unwritten)."""
        archived = None
        for form in self.table.forms(self.key_values[key]):
            rows = index.get(form, ())
            if live := [record for record in rows if record.id not in self.shelved]:
                return live, None
            archived = archived or next(iter(rows), None)
        return [], archived

    def _columns_of(self, kind: CableKind) -> tuple[str, ...]:
        if kind not in self._list_columns:
            self._list_columns[kind] = cable_list_columns(self.uow, kind.value)
        return self._list_columns[kind]

    def _current(self, record: TechOperationRecord) -> dict[str, str]:
        fields = dict(record.fields)
        if self.table.tab in EQUIPMENT_TABS:
            fields["equipmentKey"] = "id:" + str(record.id)
        if self.table.virtual:
            fields[self.table.virtual] = record.display_text
        if self.table.cables:
            fields[KIND_FIELD] = record.cable_kind or ""
        return fields

    def existing(self, keys):
        found, taken = {}, {}
        for key in keys:
            matches, archived = self._match(key, self.index)
            if archived:
                self.archived.add(key)
                self.shelved_rows[key] = archived
            elif len(matches) > 1:
                self.ambiguous.add(key)
            elif matches:
                record = matches[0]
                if record.id in taken:  # «ZHR-5» and «ZHR 5» in one load: one row
                    self.duplicates.add(key)
                    continue
                taken[record.id] = key
                self.matched[key] = record
                found[key] = self._current(record)
        return found

    def begin(self, changes: Mapping[str, Sequence[str]], new: Mapping[str, Mapping[str, Any]]) -> None:
        """Before the first write: the rows the load will write, held in one statement (`hold_load`; a dry run and SQLite
        hold nothing), then the identities of the rows it adds (`new`, `lock_new_identities`). What was committed while it
        waited is read again, once: a record archived meanwhile is refused, a cell somebody else has just changed is not
        overwritten, and every loaded key is looked up again — a row renamed away from it is not written, a row that has
        it now gets no second one."""
        if not changes and not new:
            return
        coax = self.table.tab == TechOperationTab.COAX
        hold_load(self.uow, self.records, [self.matched[key].id for key in changes],
                  articles=[str(row.get("coaxArticle") or "") for row in new.values()] if coax else ())
        if not getattr(self.uow.tech_operations, "locks", False):
            return
        if new:
            self.uow.tech_operations.wait_briefly()
            lock_new_identities(self.uow, self.table.tab, new.values())
        self.shelved = archived_record_reasons(self.uow)
        fresh = {record.id: record for record in self.uow.tech_operations.list(tab=self.table.tabs, query="", limit=100_000)}
        index = self._indexed(list(fresh.values()))
        for key, names in changes.items():
            before, now = self.matched[key], fresh.get(self.matched[key].id)
            if now is None or any(before.fields.get(name) != now.fields.get(name) for name in names) \
                    or [record.id for record in self._match(key, index)[0]] != [before.id]:
                self.changed_meanwhile.add(key)
        for key in self.key_values:  # the keys the load adds a row for
            if key not in self.matched and key not in self.ambiguous | self.duplicates | self.archived:
                found, archived = self._match(key, index)
                if found:
                    self.changed_meanwhile.add(key)
                elif archived:
                    self.archived.add(key)
                    self.shelved_rows[key] = archived

    def _schema(self, fields: dict[str, str], given: set[str]) -> dict[str, str]:
        """ОБ / ТЕР / КОАКС: a schema value given (terStep) is written to the sheet column it is read from too, so a
        later edit of the row never takes it back; a sheet column given moves its schema value (as edit_record)."""
        if not self.table.sheet_columns:
            return fields
        tab = self.table.tab.value
        keys = schema_keys(tab)
        columns = [name for name in fields if name not in keys]
        resolved = _resolve_schema(_TECH_SCHEMA[tab][0], columns)
        result = dict(fields)
        if self.table.terminals:
            resolved.update(_range_indexes(columns))
            resolved.update(terminal_card_indexes(columns))
            self._gender(result, given, columns, resolved)
        for name in sorted(given & keys):
            index = resolved.get(name, -1)
            if index < 0:
                continue
            column = columns[index]
            if column in given and fields[column] != fields[name]:
                raise RowRefused(f"{name} и «{column}» — одно и то же поле, а значения разные")
            result[column] = fields[name]
        synced = sync_schema_fields(tab, result)
        if self.table.terminals and (problems := terminal_card_problems(synced)):
            raise RowRefused("; ".join(problems))  # the CHECKs of migration 0115 would refuse the whole load
        return synced

    def _checked(self, before: Mapping[str, str], after: dict[str, str]) -> dict[str, str]:
        """REF-01 (walk 21.12.2026): a load writes what the record window would — the changed numbers the generator
        reads (`checked_numbers`) and the measured values / yes-no cells (`domain.checked_values`) of the row; a stored
        value the load does not change is not checked. A row that breaks one is refused with the field named."""
        tab = self.table.tab
        twins = terminal_field_twins(after) if self.table.terminals else {}
        # A cell the load does not change keeps its text («1.5» is not rewritten «1,5»: no silent mass change, no ETK
        # revisions); a schema value filled from its own sheet column (a row stored before the contact card) is no change
        # either — the column's text it takes is the row's own.
        held = dict(before)
        for group in twins.values():
            for name in group:
                value = str(after.get(name) or "").strip()
                if value and any(value == str(before.get(twin) or "").strip() for twin in group if twin != name):
                    held[name] = after[name]
        fields, problems = checked_numbers(tab.value, held, after)
        fields, more = checked_values(tab, held, fields, twins)
        if problems or more:
            raise RowRefused("; ".join([*problems, *more]))
        return fields

    @staticmethod
    def _gender(fields: dict[str, str], given: set[str], columns: list[str], resolved: Mapping[str, int]) -> None:
        """terGender is read from «Тип контакта» (terType): a gender given alone becomes the type when the type says
        otherwise; given with a type that says otherwise, the row is refused."""
        if "terGender" not in given:
            return
        index = resolved.get("terType", -1)
        column = columns[index] if index >= 0 else ""
        # the type as this row leaves it: given here (the key or its column), else the stored one
        current = fields.get("terType") if "terType" in given or not column else fields.get(column)
        if contact_gender(current) == fields["terGender"]:
            return
        if "terType" in given or column in given:
            raise RowRefused(f"terGender и «{column or 'terType'}» расходятся: {fields['terGender']} ≠ {current}")
        fields["terType"] = fields["terGender"]
        if column:
            fields[column] = fields["terGender"]

    def create(self, key, fields):
        with row_savepoint(self.uow):  # a refused row leaves nothing it wrote
            self._create(key, fields)

    def update(self, key, changes):
        with row_savepoint(self.uow):  # a refused row — its record and the rows it follows to are as before
            self._update(key, changes)

    def _create(self, key, fields):
        if self.table.tab in MATERIAL_CATALOG_TABS:
            removed = removed_columns(self.table.tab, self.uow)
            if any(name in removed and str(value or "").strip() for name, value in fields.items()):
                raise RowRefused("Убранный столбец можно менять только в существующей записи")
        if key in self.archived:
            raise self._refused_archived(key, self.shelved_rows[key])
        if key in self.ambiguous:
            colorless = self.table.optional_keys and not any(self.key_values[key][len(self.table.key_fields) - 1:])
            raise RowRefused(WIRE_COLOR_REASON if self.table.cables and colorless
                             else AMBIGUOUS_REASON)
        forms = set(self.table.forms(self.key_values[key]))
        if key in self.duplicates or forms & self.created:
            raise RowRefused(DUPLICATE_REASON)
        if key in self.changed_meanwhile:
            raise RowRefused(APPEARED_REASON)
        kind = None
        if self.table.cables:  # the row's base (its own, given, else the rule) and its columns
            fields = dict(fields)
            given = fields.pop(KIND_FIELD, "")
            extra = CABLE_NEW_ROW_EXTRA
            own = None if self.table.family else CableKind(CABLE_KIND_BY_TAB[self.table.tab])
            if own is not None and given and given != own.value:
                raise RowRefused(f"«{KIND_FIELD}»: строка этой таблицы — «{CABLE_KIND_LABELS[own]}», а не "
                                 f"«{CABLE_KIND_LABELS[CableKind(given)]}»")
            if own is not None or given:
                kind = own or CableKind(given)
            else:
                if self._kind_of is None:
                    self._kind_of = _kind_rule(self.uow)
                kind = self._kind_of(fields, str(fields.get(self.table.key_fields[0]) or ""))
                extra = (*extra, TYPE_FIELD)  # the type the rule chose the list by («монтажный») is kept with the row
            if kind == CableKind.LAN:  # «Число жил» («8 (4 пары)») gives an ETHERNET row its «Число пар»; kept in the row
                extra = (*extra, CORES_FIELD)
            # a new row: the list's columns and the provenance «Источник данных» (removed from the list 25.10.2026)
            if foreign := _foreign_cells(fields, (*self._columns_of(kind), *extra), {}):
                raise RowRefused(_foreign_reason(foreign, kind))
            stored = _wire_fields(kind, fields, self.uow, pad_all=True)
            if kind == CableKind.MULTI and (problem := core_colors_problem(stored)):
                raise RowRefused(problem)
            if kind == CableKind.WIRE:  # one colour; no other row of this mark and colour (`_prov_forms` found none)
                try:
                    _check_wire_row(stored, self.uow, known=self._known_wires)
                except ReferenceValidationError as error:
                    raise self._refused(key, error) from error
        else:
            stored = {name: "" for name in self.columns}  # every column of the base, so the row is editable on screen
            stored.update(fields)
        if self.table.tab in EQUIPMENT_TABS:
            key = stored.pop("equipmentKey", "")
            if not key.startswith("inventory:") or not key.removeprefix("inventory:").strip():
                raise RowRefused("Не найден UUID или источник оборудования; новая запись требует инв. номер")
            key_number = key.removeprefix("inventory:")
            number = str(stored.get("Инв. номер") or stored.get("inventoryNumber") or stored.get("Код в базе терминалов") or "")
            if number and "".join(number.split()).casefold() != key_number:
                raise RowRefused("Ключ оборудования и инв. номер расходятся")
            if not number:
                stored["Инв. номер"] = key_number.upper()
            stored["Тип"] = stored.get("Тип") or stored.get("obType") or CATALOG_TYPES[self.table.tab.value]
        stored = self._checked({}, self._schema(stored, set(fields)))
        tab = self.table.tab.value
        display = (schema_display_text(tab, stored) if self.table.sheet_columns else "") \
            or str(fields.get(self.table.key_fields[0]) or "")
        sort = _TECH_SCHEMA[tab][3] if self.table.sheet_columns else None
        sort_key = sort(_schema_values(tab, {**stored, self.table.virtual: display} if self.table.virtual else stored)) \
            if sort else display
        if self.table.virtual:
            stored.pop(self.table.virtual, None)
        try:
            # the БД.ТЕР load: a new row goes to «Наконечники» or «Терминалы» by the rule
            ter_kind = ter_kind_of(stored) if self.table.terminals and self.table.family else None
            record = TechOperationRecord.create(tab=self.table.tab, display_text=display, search_text="",
                                                source_sheet="", sort_key=sort_key, fields=stored, edited_in_erp=True,
                                                cable_kind=kind.value if kind else None, ter_kind=ter_kind)
        except ReferenceValidationError as error:
            raise RowRefused(str(error)) from error
        if self.table.cables or self.table.tab == TechOperationTab.COAX:
            # the file finds its row by the key as written: «2×0,5» beside «2x0,5» is refused by the record window's key
            try:
                self._refuse_twin(record.tab, stored)
            except ExistingRecordError as error:
                raise self._refused(key, error) from error
        try:  # the equipment links refuse before writing (a supporting unit as the machine of an operation)
            self.uow.tech_operations.save(record)
            _join_group(record, self.uow)
            _archived_follow_load(None, record, self.shelved, self.now, self.uow)
        except TerminalTwinError as refused:  # the part is there under another sign, in the other table, or as the BAG article of a row
            raise RowRefused(_twin_reason(refused.twin, self.table)) from refused
        except ReferenceValidationError as error:
            raise RowRefused(str(error)) from error
        self.created |= forms
        self.new_ids.add(record.id)
        if self.twins is not None:
            self._remember(record)
        if self.wires is not None and record.cable_kind == CableKind.WIRE.value:
            self.wires.setdefault(wire_twin_key(record.fields, cable_mark(record)), record)

    def _known_wires(self) -> Mapping[tuple[str, str], TechOperationRecord]:
        """The монтажные rows of the base and of this load, read at the first row added: after `begin`, which holds the
        marks of every row the load adds, so with the rows committed while the load waited."""
        if self.wires is None:
            self.wires = wires_by_identity(self.uow)
        return self.wires

    def _refuse_twin(self, tab: TechOperationTab, fields: Mapping[str, str]) -> None:
        """`application._check_unique` for a row the load adds — the same keys, lock and words — over an index of the base
        read ONCE per load: `_check_unique` reads the whole base for every row, a load of N rows was quadratic."""
        identities = dict(_twin_identities(tab, fields))
        if not identities:  # a монтажный wire: its mark × colour is `_check_wire_row`'s
            return
        self.uow.tech_operations.lock_identities(family_root(tab).value, sorted(identities))
        if self.twins is None:  # the first row added: after `begin`, so with the rows committed while the load waited
            self.twins = {}
            for record in self.uow.tech_operations.list(tab=tab_family(tab), query="", limit=100_000):
                self._remember(record)
        for key in identities:
            if key not in self.twins:
                continue
            words, other = self.twins[key]
            reason = archived_message(self.shelved[other.id]) if other.id in self.shelved \
                else "уже есть в базе — вторую такую запись не создаю, откройте имеющуюся"
            raise ExistingRecordError(f"{words} {reason}", existing_record(other, self.uow))

    def _remember(self, record: TechOperationRecord) -> None:
        """A record of the base in the index of `_refuse_twin`; the first of a key stays."""
        if record.tab == TechOperationTab.WIRE:  # a cable of another base is refused by a wire's mark
            identities = [(cable_twin_key(cable_mark(record)), f"Кабель «{cable_mark(record)}»")]
        else:
            identities = _twin_identities(record.tab, {MARK_FIELD: cable_mark(record)} if record.tab in CABLE_TABS
                                          else record.fields)
        for key, words in identities:
            self.twins.setdefault(key, (words, record))

    def _refused_archived(self, key: str, record: TechOperationRecord) -> RowRefused:
        return self._refused(key, ExistingRecordError(ARCHIVED_REASON, existing_record(record, self.uow)))

    def _refused(self, key: str, error: ReferenceValidationError) -> RowRefused:
        """The refusal of a row; a duplicate's keeps the row that is there for the report (`import_rows`)."""
        reason = str(error)
        if isinstance(error, ExistingRecordError):
            self.there[(key, reason)] = error.existing
        return RowRefused(reason)

    def _update(self, key, changes):
        record = self.matched[key]
        if record.id in self.shelved:  # archived while the load waited for its rows (`begin`)
            raise self._refused_archived(key, record)
        if key in self.changed_meanwhile:
            raise RowRefused(STALE_REASON)
        # an earlier row of this load may have written this one (a cell of the mark follows to its other colours)
        if (record := self.uow.tech_operations.get(record.id)) is None:  # deleted while the load waited: never written back
            raise RowRefused(STALE_REASON)
        if self.table.cables:
            if KIND_FIELD in changes:
                current = CABLE_KIND_LABELS[CableKind(record.cable_kind)]
                raise RowRefused(f"строка в базе «{current}» — перенос в другую базу делают на экране "
                                 "«Кабели и провода»")
            kind = CableKind(record.cable_kind)
            # an existing row: also the columns removed from its list 25.10.2026 (provenance, journals, prod scripts)
            if foreign := _foreign_cells(changes, (*self._columns_of(kind), *CABLE_WRITABLE[kind.value]), record.fields):
                raise RowRefused(_foreign_reason(foreign, kind))
        fields = {**record.fields, **changes}
        if (self.table.cables and record.cable_kind == CableKind.MULTI.value
                and set(changes) & {CORE_COLORS_FIELD, CORES_FIELD} and (problem := core_colors_problem(fields))):
            raise RowRefused(problem)
        if self.table.tab in EQUIPMENT_TABS:
            try:
                fields = sync_name_edits(record.fields, fields, changes)
            except ReferenceValidationError as error:
                raise RowRefused(str(error)) from error
        fields = self._checked(record.fields, self._schema(fields, set(changes)))
        display = (schema_display_text(self.table.tab.value, fields) if self.table.sheet_columns else "") \
            or record.display_text
        if self.table.tab in EQUIPMENT_TABS:
            display = updated_display(record, fields, display)
        if self.table.cables and fields == record.fields and display == record.display_text:
            return  # «−55» of the file over a stored «-55»: the same text, nothing to write
        updated = replace(record, fields=fields, display_text=display, edited_in_erp=True)
        if self.twins is not None and _twin_identities(record.tab, record.fields) != _twin_identities(updated.tab, updated.fields):
            self.twins = None  # a row of the load was renamed: the base is read again for the next new row
        if record.cable_kind == CableKind.WIRE.value and wire_twin_key(record.fields, cable_mark(record)) != wire_twin_key(updated.fields, cable_mark(updated)):
            self.wires = None
        updated = replace(updated, normalized_search=_search_text(updated))
        wire = None
        mark_key = cable_key(cable_mark(record))
        if self.table.cables and mark_key and set(changes) & set(MIRRORED_FIELDS):
            stored = self.uow.cable_structure.hookup(mark_key)
            if stored is not None:  # a structured монтажный wire follows its cells (as edit_record)
                try:
                    wire = refreshed_hookup(stored, cable_mark(updated), updated.fields, set(changes),
                                            self.uow.cable_structure.gauges())
                except ReferenceValidationError as error:
                    raise RowRefused(str(error)) from error
        try:
            self.uow.tech_operations.save(updated)
        except TerminalTwinError as refused:  # the BAG article of the file is another row's part
            raise RowRefused(_twin_reason(refused.twin, self.table)) from refused
        except ReferenceValidationError as error:
            raise RowRefused(str(error)) from error
        if wire is not None:
            self.uow.cable_structure.save_hookup(wire, self.now)
        try:  # the mark's cells go to its other colours, the connector's — to the archived rows of its article
            if self.table.cables:
                _same_wire_mark(record, updated, self.now, self.uow)
            _archived_follow_load(record.fields, updated, self.shelved, self.now, self.uow)
        except (ReferenceValidationError, StaleRecordError) as error:
            raise RowRefused(str(error)) from error


# «Ссылка → поставщик» / «Изготовитель → страна» / ГОСТ → AWG

_MAPS: dict[str, tuple[ReferenceKind, Callable[[str], str], str]] = {
    "suppliers": (ReferenceKind.SUPPLIER, normalized_supplier_key, "Ссылка → поставщик"),
    "countries": (ReferenceKind.COUNTRY, normalized_manufacturer_key, "Изготовитель → страна"),
    "gost_awg": (ReferenceKind.GOST_AWG, normalized_section_key, "ГОСТ → AWG (сечение ГОСТ, мм² → AWG)"),
}
MAP_FIELDS = ("key", "value")


def _map_value(name: str, value: Any) -> Any:
    text = _cell(name, value)
    return str(int(text)) if name == "value" and isinstance(text, str) and text.isdigit() else text


class _MapTarget(_Target):
    """Upsert into one map: a key not in it is added after the others, a known one gets the new value, nothing is
    removed. «Изготовитель → страна» compares with what the screen shows (saved rows + the seed); «ссылка →
    поставщик» never saved shows its seed, which the first write stores, as the first save on screen does."""

    def __init__(self, uow: UnitOfWork, source: str, kind: ReferenceKind, normalize: Callable[[str], str]) -> None:
        super().__init__(uow, source)
        self.kind, self.normalize = kind, normalize
        self.entries = list(uow.references.list())
        self.saved = {entry.normalized_key: entry for entry in self.entries if entry.kind == kind}
        never_saved = not any(entry.kind in (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY) for entry in self.entries)
        supplier_map = kind in (ReferenceKind.SUPPLIER, ReferenceKind.COUNTRY)
        self.materialize = SUPPLIER_BY_LINK if never_saved and supplier_map else ()
        seed = SUPPLIER_BY_LINK if kind == ReferenceKind.SUPPLIER and never_saved else (
            COUNTRY_BY_MANUFACTURER if kind == ReferenceKind.COUNTRY else ())
        self.seed = {normalize(name): (name, value) for name, value in seed}
        self.gauges = {section_key(gauge.section_mm2): gauge for gauge in uow.cable_structure.gauges()} \
            if kind == ReferenceKind.GOST_AWG else {}
        self.duplicates: set[str] = set()
        self.dirty = False

    def existing(self, keys):
        found, taken = {}, set()
        for key in keys:
            try:
                normalized = self.normalize(key)
            except ReferenceValidationError:
                continue  # refused with the reason when it is written
            if normalized in taken:
                self.duplicates.add(key)
                continue
            taken.add(normalized)
            if normalized in self.saved:
                found[key] = {"key": self.saved[normalized].key, "value": self.saved[normalized].value}
            elif normalized in self.seed:
                found[key] = {"key": self.seed[normalized][0], "value": self.seed[normalized][1]}
        return found

    def _put(self, key: str, value: str) -> None:
        if key in self.duplicates:
            raise RowRefused(DUPLICATE_REASON)
        try:
            normalized = self.normalize(key)
            current = self.saved.get(normalized)
            name = current.key if current else self.seed.get(normalized, (key,))[0]
            entry = ReferenceEntry.create(self.kind, name, value, current.position if current else 0)
        except ReferenceValidationError as error:
            raise RowRefused(str(error)) from error
        gauge = self.gauges.get(normalized)
        if gauge is not None and gauge.awg_number is not None and str(gauge.awg_number) != entry.value:
            raise RowRefused(f"в «Сечения AWG ↔ мм²» {shown(gauge.section_mm2)} мм² = {gauge.awg} AWG — ГОСТ → AWG "
                             "следует таблице сечений, поменяйте там")
        self.saved[normalized] = replace(entry, id=current.id) if current else entry
        self.dirty = True

    def create(self, key, fields):
        self._put(key, str(fields.get("value") or ""))

    def update(self, key, changes):
        self._put(key, str(changes.get("value") or ""))

    def flush(self) -> None:
        if not self.dirty:
            return
        own = list(self.saved.values())
        if self.materialize:  # the supplier seed the screen shows is stored with the first write
            seeded = [self.saved.get(self.normalize(name)) if self.kind == ReferenceKind.SUPPLIER else None
                      for name, _value in self.materialize]
            seeded = [found or ReferenceEntry.create(ReferenceKind.SUPPLIER, name, value, 0)
                      for found, (name, value) in zip(seeded, self.materialize)]
            seeded_keys = {entry.normalized_key for entry in seeded}
            own = seeded + [entry for entry in own if entry.kind != ReferenceKind.SUPPLIER
                            or entry.normalized_key not in seeded_keys]
        positions: dict[ReferenceKind, int] = {}
        placed = []
        for entry in own:
            placed.append(replace(entry, position=positions.get(entry.kind, 0)))
            positions[entry.kind] = positions.get(entry.kind, 0) + 1
        entries = tuple([entry for entry in self.entries if entry.kind not in positions] + placed)
        validate_entries(entries)
        self.uow.references.replace(entries)


# «Сечения AWG ↔ мм²»

GAUGE_FIELDS = (GAUGE_KEY, "awg", "section_mm2", "conductor_d_mm")


def _gauge_value(name: str, value: Any) -> Any:
    text = clean_value(name, value)
    if not text or name == GAUGE_KEY:
        return text
    if name == "awg":
        try:
            return WireGauge.create(awg=text, section_mm2="1").awg or ""
        except ReferenceValidationError as error:
            raise RowRefused(f"awg: {error}") from error
    number = decimal_or_none(text)
    if number is None or number <= 0:
        raise RowRefused(f"{name}: нужно число больше нуля")
    return shown(number)


def _gauge_rows(rows: Sequence[ImportRowIn]) -> tuple[list[ImportRowIn], dict[str, tuple[str | None, Decimal | None]]]:
    """Each row gets its key: «20 AWG» when it gives an AWG, else «0,5 мм²» (a key sent by the caller is replaced)."""
    keyed, sizes = [], {}
    for row in rows:
        fields = {name: value for name, value in row.fields.items() if name != GAUGE_KEY}
        try:
            awg = _gauge_value("awg", fields.get("awg")) or None
            section = decimal_or_none(_gauge_value("section_mm2", fields.get("section_mm2")) or None)
        except RowRefused:
            awg, section = None, None  # the framework refuses the row with the field's reason
        label = f"{awg} AWG" if awg else f"{shown(section)} мм²" if section is not None else ""
        if label:
            fields[GAUGE_KEY] = label
            sizes[label] = (awg, section)
        keyed.append(ImportRowIn(fields=fields or {"awg": None}, old=row.old))
    return keyed, sizes


class _GaugeTarget(_Target):
    """A size is matched by its AWG; a row without an AWG — by the section (of a size row without an AWG too). The
    ГОСТ → AWG map follows every size written (as `save_gauge`)."""

    def __init__(self, uow: UnitOfWork, source: str, sizes: Mapping[str, tuple[str | None, Decimal | None]]) -> None:
        super().__init__(uow, source)
        self.sizes = sizes
        self.gauges = uow.cable_structure.gauges()
        self.matched: dict[str, WireGauge] = {}
        self.duplicates: set[str] = set()

    @staticmethod
    def _fields(gauge: WireGauge, key: str) -> dict[str, str]:
        return {GAUGE_KEY: key, "awg": gauge.awg or "", "section_mm2": shown(gauge.section_mm2),
                "conductor_d_mm": shown(gauge.conductor_d_mm)}

    def existing(self, keys):
        found, taken = {}, set()
        for key in keys:
            awg, section = self.sizes[key]
            gauge = next((item for item in self.gauges if awg and item.awg == awg), None) or next((
                item for item in self.gauges if section is not None and item.section_mm2 == section
                and not (awg and item.awg)), None)
            if gauge is None:
                continue
            if gauge.id in taken:
                self.duplicates.add(key)
                continue
            taken.add(gauge.id)
            self.matched[key] = gauge
            found[key] = self._fields(gauge, key)
        return found

    def _save(self, before: WireGauge | None, values: Mapping[str, str]) -> None:
        others = [item for item in self.gauges if before is None or item.id != before.id]
        try:
            gauge = WireGauge.create(
                id=before.id if before else None, awg=values.get("awg") or "",
                section_mm2=values.get("section_mm2") or "", conductor_d_mm=values.get("conductor_d_mm") or "",
                position=before.position if before else max((item.position for item in self.gauges), default=-1) + 1,
            )
            validate_gauges([*others, gauge])
        except ReferenceValidationError as error:
            raise RowRefused(str(error)) from error
        self.uow.cable_structure.save_gauge(gauge)
        _sync_gost_awg(self.uow, before, gauge)
        self.gauges = [*others, gauge]

    def create(self, key, fields):
        if key in self.duplicates:
            raise RowRefused(DUPLICATE_REASON)
        self._save(None, fields)

    def update(self, key, changes):
        before = self.matched[key]
        self._save(before, {**self._fields(before, key), **changes})


# The tables

ROW_TABLES = (*TECH_TABLES, *_MAPS, "wire-gauges")
IMPORT_TABLES = (*ROW_TABLES, "hookups")
MAP_TABLES = tuple(_MAPS)


def unknown_table(table: str) -> LookupError:
    return LookupError(f"Нет таблицы «{table}» для загрузки; есть: " + ", ".join(IMPORT_TABLES))


def _table(name: str, key_fields: tuple[str, ...], fields: Sequence[str], normalize,
           optional_keys: Sequence[str] = ()) -> ImportTable:
    return ImportTable(name=name, key_fields=key_fields, fields=frozenset(fields), event_type=IMPORT_EVENT,
                       aggregate_id=_AGGREGATE, normalize=normalize, optional_keys=frozenset(optional_keys))


def _key_values(table: ImportTable, rows: Sequence[ImportRowIn]) -> dict[str, tuple[str, ...]]:
    """Each row's key string (`row_key`) → its key values, so a target matches by the values, not the joined text."""
    values = {}
    for row in rows:
        try:
            key = tuple(str(table.normalize(name, row.fields.get(name)) or "") for name in table.key_fields)
        except (RowRefused, ValueError):
            continue
        values[row_key(table, dict(zip(table.key_fields, key)))] = key
    return values


def import_rows(table: str, uow: UnitOfWork, rows: Sequence[ImportRowIn], actor: Actor, now: datetime, *,
                dry_run: bool, source: str = "api", limiter: ImportRateLimiter | None = None) -> RowsReport:
    """Rows into one table (`ROW_TABLES`) by its natural key, through `run_import`: created / updated field by field /
    unchanged / refused with the reason; nothing deleted; a БД row written is marked edited in ERP, so a mirror reload
    keeps it. One audit event `references.table_imported` (with `source`) per call that changes something."""
    check_source(source)
    if table not in ROW_TABLES:
        raise unknown_table(table)
    if len(rows) > MAX_IMPORT_ROWS:
        raise ImportTooLarge(f"Строк за раз: не больше {MAX_IMPORT_ROWS}")
    name_refusals, source_numbers = [], []
    with uow:
        uow.tech_operations.locking = not dry_run
        uow.tech_operations.archived_written = {}
        if table in TECH_TABLES:
            spec = TECH_TABLES[table]
            if spec.tab in EQUIPMENT_TABS:
                keyed_rows = []
                for number_in_file, row in enumerate(rows, start=1):
                    fields = dict(row.fields)
                    identity = fields.pop("unitId", None) or fields.pop("id", None)
                    mirror = fields.pop("mirrorKey", None)
                    number = "".join(str(fields.get("Инв. номер") or fields.get("inventoryNumber") or fields.get("Код в базе терминалов") or "").split()).casefold()
                    fields["equipmentKey"] = ("id:" + str(identity) if identity else "mirror:" + str(mirror) if mirror
                                              else str(fields.get("equipmentKey") or ("inventory:" + number if number else "")))
                    # Validate the complete input before run_import removes unchanged cells. Otherwise
                    # explicitly conflicting X/X -> X/Y would look like a valid one-alias edit.
                    try:
                        names = {spec.cell(key, fields[key]) for key in NAME_KEYS if key in fields}
                    except (RowRefused, ValueError):
                        names = set()  # the normal parser reports malformed cells with their original field
                    if len(names - {None, ""}) > 1:
                        name_refusals.append(ImportRefusal(key=fields["equipmentKey"] or f"#{number_in_file}",
                            reason="Наименование и Наменование содержат разные значения"))
                        continue
                    keyed_rows.append(ImportRowIn(fields=fields, old=row.old))
                    source_numbers.append(number_in_file)
                rows = keyed_rows
            records = uow.tech_operations.list(tab=spec.tabs, query="", limit=100_000)
            import_table = _table(table, spec.key_fields, _load_fields(spec, records, uow), spec.cell, spec.optional_keys)
            target: _Target = _TechTarget(uow, source, spec, records, _key_values(import_table, rows), now)
        elif table in _MAPS:
            kind, normalize, _label = _MAPS[table]
            import_table = _table(table, ("key",), MAP_FIELDS, _map_value)
            target = _MapTarget(uow, source, kind, normalize)
        else:
            rows, sizes = _gauge_rows(rows)
            import_table = _table(table, (GAUGE_KEY,), GAUGE_FIELDS, _gauge_value)
            target = _GaugeTarget(uow, source, sizes)
        report = run_import(import_table, rows, target, actor=actor, now=now, dry_run=dry_run, limiter=limiter)
        if name_refusals:
            # Keep diagnostics tied to the caller's row numbers after filtering invalid name pairs.
            for refusal in report.refused:
                if re.fullmatch(r"#\d+", refusal.key):
                    index = int(refusal.key[1:]) - 1
                    if 0 <= index < len(rows) and not rows[index].fields.get("equipmentKey"):
                        refusal.key = f"#{source_numbers[index]}"
            report.refused[:0] = name_refusals
        report.archived_rows = list(uow.tech_operations.archived_written.values())
        if there := getattr(target, "there", None):
            if dry_run:  # a preview's own new row cannot be opened
                there = {place: row for place, row in there.items() if row.id not in target.new_ids}
            refused = [_ExistingRefusal(key=item.key, reason=item.reason, existing=row.as_dict())
                       if (row := there.get((item.key, item.reason))) else item for item in report.refused]
            return _ReportWithExisting.model_construct(**{**dict(report), "refused": refused})
        return report


def import_schema(table: str, uow: UnitOfWork) -> dict:
    """What a table's load accepts: the key and every field name (БД.ОБ / ТЕР / КОАКС — the schema values the
    generator reads, then the sheet's own columns as «База данных» shows them)."""
    if table == "hookups":
        return {"table": table, "label": "База монтажных проводов", "key": ["марка БД.ПРОВ (серия + размер)"],
                "fields": [], "format": f"hookup-wires.json, version {HOOKUP_SEED_VERSION}"}
    if table in TECH_TABLES:
        spec = TECH_TABLES[table]
        with uow:
            records = uow.tech_operations.list(tab=spec.tabs, query="", limit=100_000)
            schema = list(spec.schema_fields())
            columns = [name for name in _sheet_columns(spec, records) if name not in schema] if spec.sheet_columns else []
            result = {"table": table, "label": spec.label, "key": list(spec.key_fields), "fields": schema + columns,
                      "schema_fields": schema if spec.sheet_columns else [], "sheet_columns": columns}
            if spec.tab in MATERIAL_TABS:
                result["fields"] = (material_columns(spec.tab, uow) if spec.tab in MATERIAL_CATALOG_TABS
                                    else _load_fields(spec, records, uow))
            if spec.tab in EQUIPMENT_TABS:
                result["fields"] = list(dict.fromkeys([*_load_fields(spec, records, uow), "unitId", "mirrorKey"]))
                result["sheet_columns"] = list(CATALOG_COLUMNS[spec.tab.value])
            if spec.optional_keys:  # БД.ПРОВ: «Цвет» is the key of a монтажный wire only
                result["optional_key"] = list(spec.optional_keys)
            if spec.cables and spec.family:  # each cable base its own columns; «Вид кабеля» chooses the base
                result["fields"] = _load_fields(spec, records, uow)
                result["kind_field"] = KIND_FIELD
                result["kinds"] = {kind.value: CABLE_KIND_LABELS[kind] for kind in CableKind}
                result["columns_by_kind"] = {kind: list(cable_list_columns(uow, kind)) for kind in CABLE_KIND_VALUES}
            elif spec.cables:  # a cable base's own load: its columns
                result["fields"] = list(cable_list_columns(uow, CABLE_KIND_BY_TAB[spec.tab]))
        return result
    if table in _MAPS:
        return {"table": table, "label": _MAPS[table][2], "key": ["key"], "fields": list(MAP_FIELDS)}
    if table == "wire-gauges":
        return {"table": table, "label": "Сечения AWG ↔ мм²", "key": ["awg", "section_mm2"],
                "fields": list(GAUGE_FIELDS[1:]), "note": "ключ — AWG; строка без AWG ищется по сечению"}
    raise unknown_table(table)
