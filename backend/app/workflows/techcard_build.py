"""Enrich an ETK build config with norms owned by the references module.

Re-run contract (owner 19.10.2026: a reference change issues a new revision of every affected ETK by itself, a
background job re-derives many cards in one run). Every enricher is idempotent and REFRESHING:
`enrich(enrich(c)) == enrich(c)`, and it rebuilds its own keys from the current references — it pops them first, so a
value the references no longer give disappears instead of lingering from the previous run.
Ownership of keys:
  * reference-owned, always overwritten: `terminalNorm` / `terminalNormB`, `markKit`, `linearTiming`, the coax ends'
    `crimpHex` / `contactDepth` / `d1`–`d3`, the assembly's `coax.vswrNorm` (no screen types them; the references are
    their only source); the operations' `equipmentTools` and a coax `machine`'s `equipment_model_id`, name and number
    (`enrich_equipment`: the equipment models of БД.ОБ, migration 0171); `shrinkRequirements` (material temperature
    and its evidence, including explicit missing/review states, independently of snapshot metadata);
  * wire `outerDiameter` / `conductorDiameter` — the one place where a person may also have typed a value. A value
    this enricher did not set (typed by hand, or from the generator) always stays (review #1452: the reference fills
    only what is empty; a different reference value goes to `refValue` and the ETK warns); a value it set earlier is
    rebuilt, and dropped where the references are silent. Which values are its own
    is recorded in the top-level `refOwned` (path → value; a value changed since then is no longer ours). Keys the
    enrichers do not own (`l1`–`l3`, lengths, …) are never touched.
The reference tables are read once per batch: `load_refs` → immutable `Refs`, `with_technology(config, refs=refs)`;
`refs_stamp(refs)` is the hash of exactly the data the enrichers read, for change detection."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace as dc_replace
from decimal import Decimal
from difflib import SequenceMatcher
from functools import cached_property
import hashlib
import json
import re
import sys
from types import MappingProxyType
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy import select

from app.modules.references.domain import EQUIPMENT_TABS
from app.modules.references.application import UnitOfWork as ReferencesUnitOfWork, archived_operation_codes, coax_dia_rows
from app.modules.references.application import archived_record_reasons, resolvable_records
from app.modules.references.cable_structure import (
    CoaxCard, HookupWire, WireGauge, decimal_or_none, gauge_gost_awg, section_key,
)
from app.modules.references.cables import hookup_series_rest
from app.modules.references.coax_vswr import (
    CustomerNormError,
    assembly_cable_card,
    cable_family_card,
    customer_norm,
    vswr_norm,
    with_customer_norm,
)
from app.modules.references.equipment import inv_key, parse_inventory
from app.modules.references.equipment_identity import ref_key
from app.modules.references.domain import (
    CABLE_TABS, TERMINAL_TABS, TechOperationTab, archive_key, cable_key, gost_awg_map, pick_wire_row,
)
from app.modules.references.wire_dia import outer_by_series
from app.modules.references.shrink_temperature import ShrinkTemperature, read_stored as read_shrink_temperature
from app.modules.references.technology import (
    AMBIGUOUS_ROW, NO_SECTION, PAIRING_DIFFERS, PAIRING_UNKNOWN, SECTION_FROM_NAME, SECTION_UNCONFIRMED,
    TECH_SNAPSHOT_SCHEMA_VERSION, TerminalRecord, WireSection, fold_wire_section, joint_wire_section,
    matching_terminal_records, resolve_terminal, row_wire_section, stated_core_section, terminal_record_for_section,
    terminal_rows, wire_section,
)
from app.modules.references import technology as technology_rules, wire_marks as wire_marks_rules
from app.modules.references.wire_marks import WireMarks, finish_mismatch
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import CRIMP_TYPES, ROTARY_CUTS, WIRE_REFERENCE_KEY, WIRE_SIMILAR_KEY, vswr_control
from app.modules.techcards.etk_derive import ACCEPTED_NORMS_KEY, NORM_UPDATES_KEY
from app.shared.persistence import AuditEventRow
from app.modules.techcards.operation_cards import resolve_template_id
from app.modules.techcards.etk_heat_shrink import (
    is_shrink, kvt_passport_series, match_shrink_material, material_association, missing_requirement, requirement_summary,
)


def _rows(records: Iterable[Any]) -> tuple[Mapping[str, Any], ...]:
    return tuple(MappingProxyType(dict(record.fields)) for record in records)


def _plain(value: object) -> object:
    return dict(value) if isinstance(value, Mapping) else str(value)


@dataclass(frozen=True)
class Refs:
    """Immutable snapshot of every reference table the enrichers read. Wire, equipment identity and heat-shrink
    references are available even without a current БД.Технология `snapshot`."""
    snapshot: Mapping[str, Any] | None
    terminal_rows: tuple[Mapping[str, Any], ...] = ()
    gost_awg: Mapping[str, int] = MappingProxyType({})
    equipment: tuple[tuple[str, Mapping[str, Any]], ...] = ()
    operations: tuple[Mapping[str, Any], ...] = ()
    gauges: tuple[WireGauge, ...] = ()
    hookups: tuple[HookupWire, ...] = ()
    wire_rows: tuple[Mapping[str, Any], ...] = ()
    coax_rows: tuple[Mapping[str, Any], ...] = ()
    dia_rows: tuple[Mapping[str, Any], ...] = ()
    coax_cards: tuple[CoaxCard, ...] = ()  # «Коаксиальные кабели»: затухание и рабочая частота для нормы КСВН
    # Модели оборудования (migration 0171: id, артикул, наименование, роль, «Для базы», инв. номера единиц) и строки
    # «Оборудование» шаблонов карт, связанные с моделью: из них ЭТК берёт `equipment_model_id` (enrich_equipment).
    equipment_models: tuple[Mapping[str, Any], ...] = ()
    template_tools: tuple[Mapping[str, Any], ...] = ()
    heat_shrink_rows: tuple[Mapping[str, Any], ...] = ()
    # The time norms of БД.ОП by code for `enrich_operation_norms` (walkthrough 21.12, TC-03): {key, code, name, tOp, tPrep,
    # tMachine, record_id}; the archived codes (their cards keep the stored times). Who changed a norm and when is read
    # from the journal only when a norm differs (`norm_edits`), never part of the stamp.
    operation_norms: tuple[Mapping[str, Any], ...] = ()
    archived_operations: tuple[str, ...] = ()
    # Loaded for the norm pass (`load_refs(norms=True)`): only then the norms are part of the stamp — with the pass off the
    # stamp is byte for byte the one before the pass existed, so no card is restamped by this code alone.
    norms: bool = False
    edit_reader: Callable[[Mapping[str, Mapping[str, Any]]], Mapping[str, Mapping[str, Mapping[str, str]]]] | None = field(
        default=None, compare=False, repr=False)
    _edits: dict[str, Mapping[str, Mapping[str, str]]] = field(default_factory=dict, compare=False, repr=False)

    def norm_edits(self, rows: Sequence[Mapping[str, Any]]) -> Mapping[str, Mapping[str, Mapping[str, str]]]:
        """record id → field → {at, by} of the given БД.ОП rows (read once per row and batch; no reader — empty)."""
        wanted = {str(row["record_id"]): row for row in rows if str(row["record_id"]) not in self._edits}
        if wanted and self.edit_reader is not None:
            found = self.edit_reader(wanted)
            for record_id in wanted:
                self._edits[record_id] = found.get(record_id) or {}
        return {str(row["record_id"]): self._edits.get(str(row["record_id"])) or {} for row in rows}

    @cached_property
    def terminal_records(self) -> tuple[TerminalRecord, ...]:
        return tuple(TerminalRecord.from_fields(fields) for fields in self.terminal_rows)

    @cached_property
    def stamp(self) -> str:
        digest = hashlib.sha256()
        parts = {
            "snapshot": self.snapshot is not None, "terminal": self.terminal_rows, "gost_awg": dict(self.gost_awg),
            "equipment": self.equipment, "operations": self.operations,
            "gauges": [asdict(item) for item in self.gauges], "hookups": [asdict(item) for item in self.hookups],
            "wire": self.wire_rows, "coax": self.coax_rows, "dia": self.dia_rows,
            "coax_cards": [_card_stamp(card) for card in self.coax_cards],
            "equipment_models": self.equipment_models, "template_tools": self.template_tools,
            "heat_shrink": self.heat_shrink_rows,
        }
        if self.norms:
            parts.update(operation_norms=self.operation_norms, archived_operations=self.archived_operations)
        for name, part in parts.items():
            digest.update(name.encode())
            digest.update(json.dumps(part, ensure_ascii=False, sort_keys=True, default=_plain).encode())
        return digest.hexdigest()


def _card_stamp(card: CoaxCard) -> dict[str, Any]:
    """What the VSWR norm reads of a cable card: its names, rated frequency and dB/m points."""
    return {
        "name": card.name_key, "aliases": sorted(alias.alias_key for alias in card.aliases),
        "max_ghz": str(card.max_operating_ghz or ""),
        "loss": sorted((str(point.freq_mhz), point.kind, point.source, str(point.loss_db_m)) for point in card.attenuation),
    }


def load_refs(references_factory: Callable[[], ReferencesUnitOfWork], *, coax: bool = True, norms: bool = False,
              archived: Iterable[Any] | None = None, replaced: Mapping[Any, Mapping[str, str]] | None = None) -> Refs:
    """Read the references once: one unit of work, every table the enrichers need. A batch calls it once and passes the
    result to every `with_technology`. `coax=False` skips the БД.КОАКС / СПР.КАБ tables (a single card without coax).
    `norms` — also who changed the БД.ОП time norms and when (the journal of the references), for a refresh that brings
    them to issued cards. Takes the references unit-of-work factory (the workflows layer never holds a bare session)."""
    with references_factory() as uow:
        metadata = uow.tech_operations.metadata()
        gauges = tuple(uow.cable_structure.gauges())
        hookups = tuple(uow.cable_structure.hookups())
        # «В архив» (L15): an archived record still resolves what names it; an active one of the same article wins.
        # `archived` — the archive to read the bases as (the «В архив» window's preview: as if the record were archived /
        # returned); None — as it is now
        shelved = archived_record_reasons(uow) if archived is None else set(archived)
        # `replaced` — record id → its cells as they would be (the «Вернуть из архива» window: the cells it brings up to date)
        as_if = (lambda records: [dc_replace(record, fields=dict(replaced[record.id])) if record.id in replaced else record
                                  for record in records]) if replaced else list
        wire_rows = _rows(resolvable_records(as_if(uow.tech_operations.list(tab=CABLE_TABS, query="", limit=10_000)), shelved))
        equipment_models, template_tools = _equipment_identity(uow)
        heat_shrink_rows = tuple(MappingProxyType({**record.fields, "_reference_id": str(record.id)})
                                for record in uow.tech_operations.list(tab=TechOperationTab.HEAT_SHRINK, query="", limit=10_000))
        if not metadata or metadata["schema_version"] != TECH_SNAPSHOT_SCHEMA_VERSION:
            # The wire Ø come from the cable bases, not from the snapshot: the ETK gets them even without it.
            return Refs(None, gauges=gauges, hookups=hookups, wire_rows=wire_rows,
                        equipment_models=equipment_models, template_tools=template_tools, heat_shrink_rows=heat_shrink_rows)
        terminal = terminal_rows(resolvable_records(
            as_if(uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=10_000)), shelved), shelved)
        # ГОСТ section → AWG from «Сечения AWG ↔ мм²» of the база монтажных проводов (the old СПР.КАБ AWG table is
        # retired, owner 12.10.2026); the stored map only when the sizes table is empty.
        gost_awg = gauge_gost_awg(gauges) or gost_awg_map(uow.references.list())
        equipment = tuple((record.display_text, MappingProxyType(dict(record.fields))) for record in uow.tech_operations.list(
            tab=EQUIPMENT_TABS, query="", limit=10_000,
        ))
        operation_records = tuple(uow.tech_operations.list(tab=TechOperationTab.OPERATION, query="", limit=100_000))
        operations = _rows(operation_records)
        operation_norms = _operation_norms(operation_records)
        archived = tuple(sorted(archived_operation_codes(uow)))
        coax_rows = _rows(resolvable_records(as_if(uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000)),
                                             shelved)) if coax else ()
        dia_rows = tuple(MappingProxyType(dict(row)) for row in coax_dia_rows(uow)) if coax else ()
        coax_cards = tuple(uow.cable_structure.cards()) if coax else ()
    return Refs(
        snapshot=MappingProxyType({
            "schema_version": metadata["schema_version"],
            "source_updated_at": metadata["source_updated_at"].isoformat() if metadata["source_updated_at"] else None,
            "imported_at": metadata["imported_at"].isoformat(),
        }),
        terminal_rows=terminal, gost_awg=MappingProxyType(dict(gost_awg)), equipment=equipment, operations=operations,
        gauges=gauges, hookups=hookups, wire_rows=wire_rows, coax_rows=coax_rows, dia_rows=dia_rows,
        coax_cards=coax_cards, equipment_models=equipment_models, template_tools=template_tools, heat_shrink_rows=heat_shrink_rows,
        operation_norms=operation_norms, archived_operations=archived, norms=norms,
        edit_reader=(lambda rows: _read_norm_edits(references_factory, rows)) if norms else None,
    )


def _equipment_identity(uow: ReferencesUnitOfWork) -> tuple[tuple[Mapping[str, Any], ...], tuple[Mapping[str, Any], ...]]:
    """The equipment models and the linked template rows (empty — a unit of work without the equipment repository)."""
    repository = getattr(uow, "equipment", None)
    if repository is None:
        return (), ()
    keys = ("id", "article", "name", "role", "display", "inventory_numbers")
    models = tuple(MappingProxyType({key: tuple(item.get(key) or ()) if key == "inventory_numbers" else str(item.get(key) or "")
                                     for key in keys}) for item in repository.models())
    tools = tuple(MappingProxyType(dict(item)) for item in repository.template_tools())
    return models, tools


def load_coax_refs(references_factory: Callable[[], ReferencesUnitOfWork]) -> tuple[
        tuple[Mapping[str, Any], ...], tuple[CoaxCard, ...], tuple[Mapping[str, Any], ...]]:
    """The current БД.КОАКС rows, «Коаксиальные кабели» cards and БД.ПРОВ rows (the cable's «Частота до, ГГц») — the
    inputs of `enrich_coax_vswr_norm` — read without the technology snapshot (the ОТК computes the norm of an old ETK
    from the references as they are now)."""
    with references_factory() as uow:
        shelved = archived_record_reasons(uow)
        rows = _rows(resolvable_records(uow.tech_operations.list(tab=TechOperationTab.COAX, query="", limit=10_000), shelved))
        cards = tuple(uow.cable_structure.cards())
        wires = _rows(resolvable_records(uow.tech_operations.list(tab=CABLE_TABS, query="", limit=10_000), shelved))
    return rows, cards, wires


def refs_stamp(refs: Refs) -> str:
    """Stable hash of the reference data the enrichers read (not of the import time: reloading the same data gives
    the same stamp); a card whose stored stamp differs has to be re-derived."""
    return refs.stamp


def with_technology(
    config: Mapping[str, Any], references_factory: Callable[[], ReferencesUnitOfWork] | None = None,
    refs: Refs | None = None, *, norms: bool = False,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The config «Создать техкарты» builds from, with terminal norms from the references snapshot, and the
    snapshot stamp for the ETK. Without a current snapshot wire Ø, equipment identity and material temperatures
    are still enriched; the technology stamp is None.
    `refs` (from `load_refs`) is used as given — a batch loads it once; without it the references are read here.
    `norms` — the time norms of БД.ОП replace the stored ones the technologist did not set (`enrich_operation_norms`):
    only the ETK refresh asks for it; the generator sends the norms of its own form. The norms a norm pass already issued
    (`ACCEPTED_NORMS_KEY` of the card's inputs) are applied first, whatever `norms` says."""
    config = apply_accepted_norms(config)
    if refs is None:
        if references_factory is None:
            return dict(config), None
        refs = load_refs(references_factory, coax=isinstance(config.get("coax"), Mapping))
    if refs.snapshot is None:
        enriched = enrich_wire_diameters(config, refs.hookups, refs.gauges, refs.wire_rows)
        enriched = enrich_equipment(enriched, refs.equipment_models, refs.template_tools)
        return enrich_shrink_temperatures(enriched, refs.heat_shrink_rows), None
    enriched = enrich_terminal_norms(config, refs.terminal_records, refs.gost_awg, wire_rows=refs.wire_rows)
    enriched = enrich_marking(enriched, refs.equipment, refs.operations)
    enriched = enrich_linear_timing(enriched, refs.operations)
    enriched = enrich_operation_norms(enriched, refs) if norms else _without_norm_updates(enriched)
    enriched = enrich_wire_diameters(enriched, refs.hookups, refs.gauges, refs.wire_rows)
    enriched = enrich_coax_hex(enriched, refs.coax_rows)
    enriched = enrich_coax_depth(enriched, refs.coax_rows)
    enriched = enrich_coax_diameters(enriched, refs.dia_rows)
    enriched = enrich_coax_vswr_norm(enriched, refs.coax_rows, refs.coax_cards, refs.wire_rows)
    enriched = enrich_equipment(enriched, refs.equipment_models, refs.template_tools)
    enriched = enrich_shrink_temperatures(enriched, refs.heat_shrink_rows)
    return enriched, dict(refs.snapshot)


def _shrink_evidence(row: Mapping[str, Any]) -> dict[str, Any]:
    temperature = read_shrink_temperature(row)
    series = kvt_passport_series(row)
    if (not series or temperature.get("needs_review") or temperature.get("lower_c") is not None
            or temperature.get("upper_c") is not None):
        return temperature
    # KVT passport p. 3, retained in tests/techcards/fixtures/etk_shrink_kvt.json.
    # A missing size-row value may use its own series; malformed/partial values stay reviewable.
    low, high = {"ТУТнг-LS": (90, 120), "ТУТ(HF)": (80, 110), "ТТК(3:1)": (115, 140),
                 "ТТК(4:1)": (115, 140)}[series]
    return {**asdict(ShrinkTemperature(
        lower_c=low, upper_c=high, kind="диапазон",
        source_url="https://lib.net.ru/files/passports/psp-hskits-hstubes.pdf#page=3",
        document="КВТ. Паспорт на термоусадочные трубки", page="3", quote=f"{low}–{high}",
    )), "basis": "series_passport", "series": series}


def enrich_shrink_temperatures(config: Mapping[str, Any], rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Resolve catalog identity before temperature; freeze the selected series and its provenance."""
    enriched = deepcopy(dict(config))
    rows = tuple(rows)

    def resolve(material: Mapping[str, str]) -> dict[str, Any]:
        resolution, found = match_shrink_material(material, rows)
        result = missing_requirement(material)
        if not found:
            return result
        evidence = [_shrink_evidence(row) for row in found]
        if resolution == "default":
            result["default_series"] = kvt_passport_series(found[0])
        if resolution != "exact":
            result.update(resolution=resolution, candidates=[{
                "reference_id": row.get("_reference_id", ""),
                "label": " ".join(str(value) for value in (
                    row.get("Производитель"), row.get("Серия") or row.get("Наименование"),
                    f"{row.get('Размер до, мм', '')}/{row.get('Размер после, мм', '')}", row.get("Цвет"),
                ) if value),
                "temperature": temperature,
            } for row, temperature in zip(found, evidence)])
        # Different source documents for the same thermal requirement are not a thermal conflict.
        # Preserve each source on its candidate; never pick one source as the common source.
        thermal_keys = ("lower_c", "upper_c", "kind", "characteristic_c")
        signatures = [tuple(item.get(key) for key in thermal_keys) for item in evidence]
        conflict = (any(item != evidence[0] for item in evidence[1:]) if resolution == "exact"
                    else any(signature != signatures[0] for signature in signatures[1:]))
        temperature = {key: value if all(item.get(key) == value for item in evidence) else ""
                       for key, value in evidence[0].items()}
        if any(item.get("needs_review") for item in evidence) or conflict:
            result.update(status="review", reason="Данные справочника требуют проверки или противоречат друг другу",
                          evidence=evidence)
        elif temperature["lower_c"] is None and temperature["upper_c"] is None:
            result["temperature"] = temperature
        elif not temperature["kind"]:
            result.update(status="review", reason="Не задан вид температуры усадки", temperature=temperature)
        else:
            result.update(status="resolved", temperature=temperature, reason="")
        if len(found) == 1 and found[0].get("_reference_id"):
            result["reference_id"] = found[0]["_reference_id"]
        if resolution != "exact":
            result["display_text"] = requirement_summary(result)
        return result

    for op in enriched.get("ops") or []:
        if not isinstance(op, dict):
            continue
        op.pop("shrinkRequirements", None)
        materials = material_association(op, enriched)
        if materials:
            op["shrinkMaterials"] = [{"art": material["article"], "name": material["name"]} for material in materials]
        if is_shrink(op):
            op["shrinkRequirements"] = [resolve(material) for material in materials] or [missing_requirement()]
    return enriched



def _millimetres(value: object) -> float | None:
    number = decimal_or_none(value)
    return float(number) if number is not None and number > 0 else None


WIRE_DIAMETER_KEYS = ("outerDiameter", "conductorDiameter")


def enrich_wire_diameters(
    config: Mapping[str, Any], hookups: Iterable[HookupWire], gauges: Iterable[WireGauge],
    prov_rows: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Copy of the config whose wires carry `outerDiameter` / `conductorDiameter` (mm, numbers) of their БД.ПРОВ
    record: the outer Ø from the монтажный провод (else the БД.ПРОВ cell «Наружный диаметр, мм»), the conductor Ø
    from the «Сечения AWG ↔ мм²» row of that wire (a БД.ПРОВ cable without a монтажный record — by its «AWG», else its
    «Сечение, мм2»). The record is found by the wire's article, then its name, ignoring case, spaces, hyphens; a
    BOM name with more words after the mark («UL1007 24AWG красный») — by its longest leading words (two at least)
    that are a mark. A wire of a series of the база монтажных without its own record is read as the generator reads
    it (`tcGenLogic` «Ø изоляции по маркам»): the series in the name, its AWG («24AWG») or section («0,2») → the size
    row, the Ø of that series and size. Nothing found — no key (the ETK shows «—»), never a number from nowhere."""
    enriched = deepcopy(dict(config))
    gauges = list(gauges)
    hookups = list(hookups)
    by_gauge = {gauge.id: gauge for gauge in gauges}
    by_awg = {gauge.awg: gauge for gauge in gauges if gauge.awg}
    by_section = {section_key(gauge.section_mm2): gauge for gauge in gauges}
    by_mark = {wire.mark_key: wire for wire in hookups}
    series_outer = outer_by_series(hookups)
    # БД.ПРОВ rows by mark: a монтажный wire has a row per colour (owner 20.10.2026), all with the same values but the
    # colour and the offer — the row of the label's colour when there is one, else the mark's first (`pick_wire_row`)
    prov_by_mark: dict[str, list[Mapping[str, Any]]] = {}
    for row in prov_rows:
        if cable_key(row.get("Марка")):
            prov_by_mark.setdefault(cable_key(row.get("Марка")), []).append(row)
    prov: dict[str, Mapping[str, Any]] = {key: rows[0] for key, rows in prov_by_mark.items()}

    other_finish: set[str] = set()

    def known(label: object) -> str:
        words = str(label or "").split()
        for count in range(len(words), 1, -1):
            key = cable_key(" ".join(words[:count]))
            if key in by_mark or key in prov:
                rest = " ".join(words[count:])
                if finish_mismatch(rest, [row.get("Цвет") for row in prov_by_mark.get(key, ())]):
                    other_finish.add(str(label))  # «… серебро» of a mark without that finish: another wire (#1452)
                    return ""
                if key in prov:  # «UL1007 24AWG красный»: the words after the mark name the colour
                    prov[key] = pick_wire_row(prov_by_mark[key], rest) or prov[key]
                return key
        key = cable_key(label)
        return key if key in by_mark or key in prov else ""

    def row_gauge(row: Mapping[str, Any]) -> WireGauge | None:
        awg = re.match(r"\s*(\d+)", str(row.get("AWG") or ""))
        section = decimal_or_none(row.get("Сечение, мм2"))
        return ((by_awg.get(str(int(awg.group(1)))) if awg else None)
                or (by_section.get(section_key(section)) if section is not None and section > 0 else None))

    def by_record(key: str) -> dict[str, float | None]:
        record, row = by_mark.get(key), prov.get(key)
        outer = _millimetres(record.outer_d_mm) if record is not None else None
        if outer is None and row is not None:
            outer = _millimetres(row.get("Наружный диаметр, мм"))
        gauge = by_gauge.get(record.gauge_id) if record is not None else row_gauge(row) if row is not None else None
        return {"outerDiameter": outer, "conductorDiameter": _millimetres(gauge.conductor_d_mm) if gauge else None}

    def by_series(label: object) -> dict[str, float | None]:
        found = hookup_series_rest(str(label or ""))
        if found is None:
            return {}
        series, rest = found
        awg = re.search(r"(\d+)\s*AWG", str(label or "").upper())
        if awg:
            candidates = [by_awg.get(str(int(awg.group(1))))]
        else:
            # «ПуГВ 1х0,75»: the number before «х» counts the cores, not the section.
            numbers = re.findall(r"\d+(?:[.,]\d+)?", re.sub(r"\d+\s*[ХX×*]\s*(?=\d)", " ", rest))
            candidates = [by_section.get(section_key(Decimal(number.replace(",", ".")))) for number in numbers]
        sizes = [gauge for gauge in candidates if gauge is not None]
        gauge = next((item for item in sizes if (series, item.id) in series_outer), sizes[0] if sizes else None)
        if gauge is None:
            return {}
        return {"outerDiameter": _millimetres(series_outer.get((series, gauge.id))),
                "conductorDiameter": _millimetres(gauge.conductor_d_mm)}

    marks = WireMarks([*((key, str(rows[0].get("Марка") or "")) for key, rows in prov_by_mark.items()),
                       *((wire.mark_key, wire.mark) for wire in hookups)],
                      {key: [row.get("Цвет") for row in rows] for key, rows in prov_by_mark.items()})

    def normalised(labels: Sequence[object]) -> tuple[str, tuple[str, ...]]:
        """(reader key, similar marks) by the normalised name (`wire_marks`), first label that finds one."""
        similar: tuple[str, ...] = ()
        for label in labels:
            if not str(label or "").strip():
                continue
            match = marks.find(label)
            if match.key:
                if match.key in prov_by_mark:
                    prov[match.key] = pick_wire_row(prov_by_mark[match.key], match.colour) or prov[match.key]
                return match.key, ()
            similar = similar or match.similar
        return "", similar

    def diameters(wire: Mapping[str, Any]) -> tuple[dict[str, float], tuple[str, ...]]:
        labels = (wire.get("art"), wire.get("name"))
        found = next((by_record(key) for key in map(known, labels) if key), None)
        if found is None and not other_finish & {str(label) for label in labels}:
            # The series rule would read «… серебро» as the plain wire of the series: not for another finish.
            found = next((item for item in map(by_series, labels) if item), None)
        similar: tuple[str, ...] = ()
        if found is None:
            # 13.12.2026: what the old lookup misses — the same mark written differently (`wire_marks`).
            key, similar = normalised(labels)
            found = by_record(key) if key else {}
        return {name: value for name, value in found.items() if value is not None}, similar

    # Refresh: a value this enricher set last time (`refOwned`: path → value) is ours and is rebuilt from the references;
    # any other value is not (typed by hand) and stays where the references are silent.
    owned_before = enriched.get("refOwned") if isinstance(enriched.get("refOwned"), dict) else {}
    owned_now: dict[str, float] = {}
    lists = [("wires", enriched.get("wires"))] + [
        (f"ops/{index}/wires", op.get("wires")) for index, op in enumerate(enriched.get("ops") or []) if isinstance(op, dict)]
    for path, wires in lists:
        for position, wire in enumerate(wires if isinstance(wires, list) else []):
            if not isinstance(wire, dict):
                continue
            found, similar = diameters(wire)
            # Reference-owned like the Ø: rebuilt on every run, gone when the name finds its row.
            wire.pop(WIRE_SIMILAR_KEY, None)
            wire.pop(WIRE_REFERENCE_KEY, None)
            if similar:
                wire[WIRE_SIMILAR_KEY] = list(similar)
            differs: dict[str, float] = {}
            for name in WIRE_DIAMETER_KEYS:
                spot = f"{path}/{position}/{name}"
                ours = spot in owned_before and wire.get(name) == owned_before[spot]
                typed = not ours and wire.get(name) not in (None, "")
                if name in found and not typed:
                    wire[name] = found[name]
                    owned_now[spot] = found[name]
                elif name in found:
                    # A value typed in the card wins (review #1452); the base's other value is said, not taken.
                    if _millimetres(wire.get(name)) != found[name]:
                        differs[name] = found[name]
                elif ours:
                    wire.pop(name, None)  # the references no longer give it
            if differs:
                wire[WIRE_REFERENCE_KEY] = differs
    if owned_now:
        enriched["refOwned"] = dict(sorted(owned_now.items()))
    else:
        enriched.pop("refOwned", None)
    return enriched


# Маркировка по КД (владелец 12.10.2026): оборудование видов меток из «Оборудования» (поле «Для базы») и нормы БД.ОП
# их отдельных шагов. Хлястик печатает флажковый маркиратор (в базе с моделью — ZCUT-RT430, «Монтаж маркировки»),
# надписи на трубках — принтер трубок, отрезки — автомат резки термоусаживаемых трубок, усадка — термовоздушная станция
# (её же ставит БД.ОП усадки HEAT_TYT_*). Ключи — etk_marking.EQUIPMENT_DEFAULTS / TIME_ROWS.
MARK_EQUIPMENT = {
    "flagPrinter": re.compile(r"маркиратор[^/]*(флаж|флаш)", re.IGNORECASE),
    "tubePrinter": re.compile(r"принтер[^/]*трубок", re.IGNORECASE),
    "tubeCutter": re.compile(r"резки[^/]*термоусаж[^/]*трубок", re.IGNORECASE),
    "heater": re.compile(r"термовоздушн", re.IGNORECASE),
}
MARK_NORMS = {"flagPrint": "INS_MARK_AUTO", "tubePrint": "PRINT_MARK", "tubeCut": "CUT_TUT_short", "heat": "HEAT_TYT_short"}


def _equipment_pick(pattern: re.Pattern[str], equipment: Iterable[tuple[str, Mapping[str, Any]]]) -> dict[str, str] | None:
    """Первая запись «Оборудования» по виду; запись с моделью («ZCUT-RT430/…») раньше безымянной («/Маркиратор…»)."""
    found = [(name.strip(), fields) for name, fields in equipment if pattern.search(name or "")]
    found.sort(key=lambda item: item[0].startswith("/"))
    if not found:
        return None
    name, fields = found[0]
    return {"name": name, "inventory": str(fields.get("Инв. номер") or "").strip()}


def enrich_marking(
    config: Mapping[str, Any], equipment: Iterable[tuple[str, Mapping[str, Any]]], operations: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Copy of the config whose marking-by-KD operations (insMark with a mark list) carry `markKit`: the equipment
    of each mark kind and the БД.ОП norms of its own steps (None — not in the references)."""
    enriched = deepcopy(dict(config))
    for item in enriched.get("ops") or []:
        if isinstance(item, dict):
            item.pop("markKit", None)  # rebuilt below; an operation that no longer qualifies drops it
    ops = [item for item in enriched.get("ops") or [] if isinstance(item, dict) and item.get("type") == "insMark"
           and any(isinstance(mark, Mapping) and (mark.get("text") or mark.get("target")) for mark in item.get("marks") or [])]
    if not ops:
        return enriched
    equipment = tuple(equipment)
    norms: dict[str, dict[str, str]] = {}
    for fields in operations:
        code = str(fields.get("opNumber") or "").strip()
        if code and code not in norms:
            norms[code] = {"code": code, "operation_seconds": str(fields.get("tOp") or ""),
                           "setup_seconds": str(fields.get("tPrep") or "")}
    kit = {
        "equipment": {key: _equipment_pick(pattern, equipment) for key, pattern in MARK_EQUIPMENT.items()},
        "norms": {key: norms.get(code) or {"code": code} for key, code in MARK_NORMS.items()},
    }
    for op in ops:
        op["markKit"] = deepcopy(kit)
    return enriched



# --- Оборудование по ID (владелец 05.11.2026, migration 0171) ---
# Строки «Оборудование» карты и станок резки коаксиала (`machine`) несут `equipment_model_id` модели БД.ОБ; название и
# инв. номер — по текущей записи модели: переименование модели или перенумерация единиц видны в ЭТК. Текст шаблона, который
# называет модель (артикул и наименование совпадают; «(R)», регистр и пробелы не в счёт), остаётся как есть — ЭТК не
# меняется оттого, что строка получила ID. Обеспечивающее оборудование (компрессор, чиллер) машиной операции не бывает.
EQUIPMENT_TOOLS = "equipmentTools"
EQUIPMENT_ID = "equipment_model_id"
SUPPORTING_ROLE = "supporting"
_RETIRED_MARK = re.compile(r"\(R\)", re.IGNORECASE)
_SAME_NAME = 0.85  # опечатка в БД.ОБ («прес» / «пресс») — то же наименование, не переименование


def _plain_text(value: object) -> str:
    return " ".join(_RETIRED_MARK.sub("", str(value or "")).casefold().split())


def _label_parts(text: str) -> tuple[str, str, str]:
    """«BZW-886+Q2 | Станок … мал. — кабель Ø до 5,5 мм» → артикул, наименование, примечание (« — …» или «»)."""
    head, dash, note = str(text or "").partition(" — ")
    article, bar, name = head.partition(" | ")
    if not bar:
        article, name = "", head
    return article.strip(), name.strip(), f"{dash}{note}" if dash else ""


def _same_name(given: str, current: str) -> bool:
    left, right = _plain_text(given), _plain_text(current)
    return left == right or bool(right and right in left) or SequenceMatcher(None, left, right).ratio() >= _SAME_NAME


def _renamed(article: str, name: str, model: Mapping[str, Any]) -> bool:
    """The text named the model and the model has a new article or a new name since. A text whose article and name
    both differ from the model is the template's own wording (linked by the inventory number) — it stays."""
    if not str(model.get("name") or "").strip():
        return False
    same_article = _plain_text(article) == _plain_text(model.get("article"))
    return same_article != _same_name(name, str(model.get("name") or ""))


def _model_label(model: Mapping[str, Any]) -> tuple[str, str]:
    return str(model.get("article") or "").strip(), str(model.get("name") or "").strip()


def _shown_tool_name(text: str, model: Mapping[str, Any]) -> str:
    article, name, note = _label_parts(text)
    if not _renamed(article, name, model):
        return text
    new_article, new_name = _model_label(model)
    return (f"{new_article} | {new_name}" if new_article else new_name) + note


def _family(value: object) -> tuple[str, int] | None:
    parsed = parse_inventory(str(value or ""))
    return (parsed.prefix, parsed.base) if parsed is not None else None


def _shown_inventory(given: str, model: Mapping[str, Any]) -> str:
    """The given number while it names a unit of the model (or the model's number «ОБ.071.X» / «ОБ.094»), else the
    first unit's number (the units were renumbered); empty, or a model without units — as given."""
    numbers = [str(item) for item in model.get("inventory_numbers") or () if str(item).strip()]
    if not str(given or "").strip() or not numbers:
        return given
    if inv_key(given) in {inv_key(item) for item in numbers}:
        return given
    family = _family(given)
    if family is not None and family in {_family(item) for item in numbers}:
        return given
    return numbers[0]


class _Models:
    def __init__(self, models: Iterable[Mapping[str, Any]]):
        self.by_id = {str(item["id"]): item for item in models}
        self.inventories: dict[str, set[str]] = {}
        self.families: dict[tuple[str, int], set[str]] = {}
        self.texts: dict[str, set[str]] = {}
        for model_id, item in self.by_id.items():
            for number in item.get("inventory_numbers") or ():
                self.inventories.setdefault(inv_key(number), set()).add(model_id)
                if (family := _family(number)) is not None:
                    self.families.setdefault(family, set()).add(model_id)
            article, name = _model_label(item)
            for text in (item.get("display"), f"{article}/{name}" if name else ""):
                if key := ref_key(_RETIRED_MARK.sub("", str(text or ""))):
                    self.texts.setdefault(key, set()).add(model_id)

    def machine(self, machine: Mapping[str, Any]) -> Mapping[str, Any] | None:
        """The model of a chosen machine: its own id, else the one model of its inventory number (the unit, then the
        model number), else of its «артикул/наименование»; several — none."""
        known = self.by_id.get(str(machine.get(EQUIPMENT_ID) or ""))
        if known is not None:
            return known
        inventory = str(machine.get("inventory") or "")
        family = _family(inventory)
        text = ref_key(_RETIRED_MARK.sub("", f"{machine.get('model') or ''}/{machine.get('name') or ''}"))
        for found in (self.inventories.get(inv_key(inventory)) if inventory.strip() else None,
                      self.families.get(family) if family is not None else None, self.texts.get(text)):
            if found:
                return self.by_id[next(iter(found))] if len(found) == 1 else None
        return None


def enrich_equipment(
    config: Mapping[str, Any], models: Iterable[Mapping[str, Any]], template_tools: Iterable[Mapping[str, Any]],
    template_codes: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """Copy of the config whose operations carry the equipment models: `equipmentTools` — the linked «Оборудование»
    rows of the operation's template (position, the text and number the link was made on, the model id, the name and
    number to show); a coax `machine` gets `equipment_model_id` and its name and number from the model, and goes when
    its model is supporting equipment. Refreshing: `equipmentTools` is rebuilt every run."""
    enriched = deepcopy(dict(config))
    index = _Models(models)
    by_template: dict[str, list[Mapping[str, Any]]] = {}
    for row in template_tools:
        by_template.setdefault(str(row.get("template_id") or ""), []).append(row)
    for op in enriched.get("ops") or []:
        if not isinstance(op, dict):
            continue
        op.pop(EQUIPMENT_TOOLS, None)
        tools = []
        # A former side's id (0192) takes the links of the merged template, as the builder takes its card.
        template_id = resolve_template_id(op.get("templateId"), op.get("opNum"), by_template, template_codes) or ""
        for row in by_template.get(template_id, ()):
            model = index.by_id.get(str(row.get("model_id") or ""))
            if model is None:
                continue
            text, number = str(row.get("tool_name") or ""), str(row.get("inventory_number") or "")
            tools.append({"position": int(row.get("position") or 0), "tool": text, "inventory_number": number,
                          EQUIPMENT_ID: str(model["id"]), "name": _shown_tool_name(text, model),
                          "inventory": _shown_inventory(number, model)})
        if tools:
            op[EQUIPMENT_TOOLS] = tools
        machine = op.get("machine")
        if op.get("type") not in ROTARY_CUTS or not isinstance(machine, Mapping):
            continue
        model = index.machine(machine)
        if model is None:
            continue
        if model.get("role") == SUPPORTING_ROLE:
            op.pop("machine")  # компрессор / чиллер не станок операции: остаётся оборудование карты
            continue
        article, name = str(machine.get("model") or ""), str(machine.get("name") or "")
        if _renamed(article, name, model):
            article, name = _model_label(model)
        op["machine"] = {**machine, "model": article, "name": name,
                         "inventory": _shown_inventory(str(machine.get("inventory") or ""), model),
                         EQUIPMENT_ID: str(model["id"])}
    return enriched

# --- Нормы времени БД.ОП в выданных ЭТК (обход 21.12.2026, TC-03; координатор: «да», владелец: «реши сам») ---
# Норма, которую генератор взял из БД.ОП, а технолог не трогал, идёт за справочником: поменяли «Время подготовки» в
# строке операции — обновление ЭТК выпускает новую ревизию карты с новой нормой. Время, введённое технологом в форме
# генератора (снимок формы `gen_state.S.times`: запись операции под той же карточкой), и правка операции в самой ЭТК
# (overrides) остаются. Код не переназначается: норма берётся только у строки того же кода (`opNum`), архивная
# операция и код, которого в БД.ОП больше нет (слит с другим), оставляют записанное время. Пустое записанное время
# (норма не задана, «Погонная» трубка без нормы на штуку) и пустая норма справочника ничего не меняют.
NORM_FIELDS = ("tPrep", "tOp", "tMachine")
# The journal of БД.ОП row edits: a row edit (screen, operation card — `record_id`, `fields`) and a value corrected by a
# maintenance script outside the app (`tab`, `article`, `field`, `old`, `new`; `article` is the record's article in ANY
# base — only `tab` «op» rows, whose article is the operation code, are read).
_EDITED = "references.tech_record_edited"
_CORRECTED = "references.tech_record_value_corrected"


def _operation_norms(records: Iterable[Any]) -> tuple[Mapping[str, Any], ...]:
    """The time norms by code, the first row of a code winning — in the order of `tech_operations.list`, the order of the
    list the generator form reads (`GET /api/references/tech-operations?tab=op`, archived rows included) and takes the
    first of (`matchOpByTitle`). The schema keys tOp / tPrep / tMachine are what the form reads (`opFromFields`; a
    cyclogram edit writes its recomputed column and the key follows it, `references._edit_in`)."""
    rows = []
    seen: set[str] = set()
    for record in records:
        fields = record.fields
        code = str(fields.get("opNumber") or "").strip()
        key = code  # the code exactly, as `enrich_linear_timing` matches it: one rule for the nodes and the norms
        if not key or key in seen:
            continue
        seen.add(key)
        rows.append(MappingProxyType({
            "key": key, "code": code, "name": str(fields.get("opName") or "").strip(), "record_id": str(record.id),
            **{name: str(fields.get(name) or "") for name in NORM_FIELDS},
        }))
    return tuple(rows)


def _norm_field(name: object) -> str | None:
    """The generator field of an edited БД.ОП column («Время подготовки, сек» → tPrep); None — not a time norm."""
    text = " ".join(str(name or "").casefold().split())
    if text == "tprep" or text.startswith("время подготовки"):
        return "tPrep"
    if text == "tmachine" or text.startswith("время машины"):
        return "tMachine"
    if text == "top" or text.startswith("время операции"):
        return "tOp"
    return None


def _read_norm_edits(references_factory: Callable[[], ReferencesUnitOfWork],
                     rows: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Mapping[str, Mapping[str, str]]]:
    with references_factory() as uow:
        return _norm_edits(uow, rows)


def _norm_edits(uow: Any, rows: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Mapping[str, Mapping[str, str]]]:
    """Who made each PRESENT time norm of the given БД.ОП rows (record id → its norm row) and when: record id → field →
    {at, by}. The latest journal event of the field decides: a row edit made it; a script's correction made it only when
    its `new` is the present value — otherwise, or with no event, nobody is named (the line has no date and no name).
    Only the events of these rows are read (by record id, by code)."""
    session = getattr(uow, "session", None)
    if session is None or not rows:
        return {}
    events: list[tuple[Any, str, str, str, str | None]] = []  # (when, record, field, who, the corrected value | None — an edit)
    edited = session.execute(
        select(AuditEventRow.details, AuditEventRow.occurred_at, AuditEventRow.actor_name)
        .where(AuditEventRow.event_type == _EDITED, AuditEventRow.details["record_id"].as_string().in_(list(rows))))
    for details, occurred_at, actor_name in edited:
        if not isinstance(details, Mapping) or details.get("tab") not in (None, TechOperationTab.OPERATION.value):
            continue
        for name in details.get("fields") or []:
            if field_name := _norm_field(name):
                events.append((occurred_at, str(details["record_id"]), field_name, str(actor_name or ""), None))
    by_code = {str(row["code"]): record_id for record_id, row in rows.items()}
    corrected = session.execute(
        select(AuditEventRow.details, AuditEventRow.occurred_at, AuditEventRow.actor_name)
        .where(AuditEventRow.event_type == _CORRECTED, AuditEventRow.details["tab"].as_string() == TechOperationTab.OPERATION.value,
               AuditEventRow.details["article"].as_string().in_(list(by_code))))
    for details, occurred_at, actor_name in corrected:
        if not isinstance(details, Mapping) or (field_name := _norm_field(details.get("field"))) is None:
            continue
        events.append((occurred_at, by_code[str(details["article"])], field_name, str(actor_name or ""),
                       str(details.get("new") or "")))
    found: dict[str, dict[str, dict[str, str]]] = {}
    for occurred_at, record_id, field_name, who, new in sorted(events, key=lambda item: _moment(item[0]), reverse=True):
        if field_name in found.get(record_id, {}):
            continue  # the latest event of the field decided already
        present = rows[record_id].get(field_name)
        made = new is None or _number_of(generator_number(new)) == _number_of(generator_number(present))
        found.setdefault(record_id, {})[field_name] = {"at": occurred_at.isoformat(), "by": who} if made else {}
    return {key: {name: item for name, item in value.items() if item} for key, value in found.items()}


def _moment(value: Any) -> Any:
    """SQLite gives naive times, PostgreSQL aware ones: order both the same way."""
    return value.replace(tzinfo=None) if getattr(value, "tzinfo", None) is not None else value


def generator_number(value: object) -> str:
    """A БД.ОП norm as the generator form puts it into the config (`opRow` → `canonNumber_`): the decimal comma becomes a
    point, a number written with thousands spaces («1 800») becomes plain, anything else stays as written."""
    raw = str(value if value is not None else "").replace(",", ".", 1)
    stripped = raw.strip()
    if not re.search(r"[,\s]", stripped):
        return raw
    clean = re.sub(r"[ \u00a0\u202f]", "", stripped) if re.fullmatch(r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?", stripped) else stripped
    if not re.fullmatch(r"\d+(?:[.,]\d+)?", clean):
        return raw
    number = float(clean.replace(",", "."))
    text = repr(number)
    return text[:-2] if text.endswith(".0") else text


def _number_of(value: object) -> Decimal | None:
    number = decimal_or_none(str(value if value is not None else "").strip().replace(",", "."))
    return number if number is not None and number.is_finite() else None


def _same_times(op: Mapping[str, Any], own: Mapping[str, Any]) -> bool:
    return all(_number_of(op.get(name)) == _number_of(generator_number(own.get(name))) for name in NORM_FIELDS)


def manual_times(config: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The technologist's own times of the generator form (`gen_state.S.times`: opKey → {tmpl, tPrep, tOp, tMachine,
    fp?}); None — the card has no form snapshot (built before it existed, or not in a generator tab): which of its
    times were typed by hand cannot be told."""
    state = config.get("gen_state")
    form = state.get("S") if isinstance(state, Mapping) else None
    times = form.get("times") if isinstance(form, Mapping) else None
    return times if isinstance(times, Mapping) else None


def _typed_by_hand(op: Mapping[str, Any], own: Mapping[str, Any], op_keys: set[str]) -> bool:
    """The form's rule (`opRow`): the operation's own entry under the same card is the technologist's time (with or
    without the PR #1511 fingerprint). An operation that borrows the card of another key (`tmplFrom`, not an operation
    of its own) uses that key's entry: an entry of a key no operation has, under the same card, with exactly the stored
    times, is taken for it."""
    template = str(op.get("templateId") or "")
    entry = own.get(str(op.get("opKey") or ""))
    if isinstance(entry, Mapping) and str(entry.get("tmpl") or "") == template:
        return True
    return any(isinstance(item, Mapping) and key not in op_keys and str(item.get("tmpl") or "") == template
               and _same_times(op, item) for key, item in own.items())


def _same_operation(op: Mapping[str, Any], item: Mapping[str, Any], index: int, twins: Counter) -> bool:
    """A noted norm belongs to this operation of the config: by the generator's opKey; without one by its place and
    type — and only while no other operation of the config has the same code and type (reordered twins could be taken
    for each other: then the norm is not applied, the reference gives it again). The operation still has the code."""
    code = str(op.get("opNum") or "").strip()
    if code != str(item.get("code") or "").strip():
        return False
    if op.get("opKey") and item.get("opKey"):
        return str(op["opKey"]) == str(item["opKey"])
    if twins[(code, str(op.get("type") or ""))] > 1:
        return False
    return index == item.get("index") and str(op.get("type") or "") == str(item.get("type") or "")


def apply_accepted_norms(config: Mapping[str, Any]) -> Mapping[str, Any]:
    """The config whose operations hold the norms a norm pass issued (`ACCEPTED_NORMS_KEY`); no such key — as given. A
    time the technologist typed in the form (`_typed_by_hand`) wins over an issued norm."""
    accepted = config.get(ACCEPTED_NORMS_KEY) if isinstance(config, Mapping) else None
    if not accepted:
        return config
    result = deepcopy(dict(config))
    ops = [op for op in result.get("ops") or [] if isinstance(op, dict)]
    own = manual_times(result) or {}
    op_keys = {str(op.get("opKey")) for op in ops if op.get("opKey")}
    twins = Counter((str(op.get("opNum") or "").strip(), str(op.get("type") or "")) for op in ops if not op.get("opKey"))
    for index, op in enumerate(result.get("ops") or []):
        if not isinstance(op, dict) or _typed_by_hand(op, own, op_keys):
            continue
        for item in accepted:
            if isinstance(item, Mapping) and item.get("field") in NORM_FIELDS and _same_operation(op, item, index, twins):
                op[str(item["field"])] = str(item.get("value") or "")
    return result


def accept_norms(inputs: Mapping[str, Any] | None, document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The card's inputs with the norms the derived `document` brought from БД.ОП recorded as issued
    (`ACCEPTED_NORMS_KEY`, one entry per operation and field, the newest value): saved together with the revision, so
    every later derive — the norm pass on or off — starts from them. Nothing brought — the inputs as they are."""
    updates = etk_derive.norm_updates(document)
    if not isinstance(inputs, Mapping) or not updates:
        return dict(inputs) if isinstance(inputs, Mapping) else None
    entries = {(item.get("opKey") or item.get("index"), item.get("field")): dict(item)
               for item in inputs.get(ACCEPTED_NORMS_KEY) or [] if isinstance(item, Mapping)}
    for item in updates:
        entries[(item.get("opKey") or item.get("index"), item.get("field"))] = {
            name: item.get(name) for name in ("opKey", "index", "type", "code", "field")} | {"value": item.get("new")}
    return {**deepcopy(dict(inputs)), ACCEPTED_NORMS_KEY: list(entries.values())}


def _without_norm_updates(config: Mapping[str, Any]) -> dict[str, Any]:
    enriched = dict(config)
    enriched.pop(NORM_UPDATES_KEY, None)
    return enriched


def norms_checkable(config: Mapping[str, Any] | None) -> bool:
    """Whether `enrich_operation_norms` can tell the technologist's times from the reference's in this config."""
    return isinstance(config, Mapping) and config.get("mode") != "manual" and manual_times(config) is not None


def enrich_operation_norms(config: Mapping[str, Any], refs: Refs) -> dict[str, Any]:
    """Copy of the config whose operations take today's БД.ОП time norms (tPrep / tOp / tMachine, written as the
    generator writes them) where the stored norm came from the reference; `NORM_UPDATES_KEY` lists what changed and
    who changed it in БД.ОП and when (the journal's «why»). Refreshing: the list is rebuilt from the config as stored,
    so a second run gives the same config. Not touched: a card without the form snapshot, the «Ручная сборка» tab, a time
    typed by hand, an archived code, a code БД.ОП no longer has, an empty stored time, an empty reference norm, a
    number equal to the stored one written otherwise («6.00» / «6»)."""
    enriched = _without_norm_updates(deepcopy(dict(config)))
    if not norms_checkable(enriched):
        return enriched
    own = manual_times(enriched) or {}
    ops = [op for op in enriched.get("ops") or [] if isinstance(op, dict)]
    op_keys = {str(op.get("opKey")) for op in ops if op.get("opKey")}
    rows = {str(row["key"]): row for row in refs.operation_norms}
    archived = set(refs.archived_operations)
    updates = []
    for index, op in enumerate(enriched.get("ops") or []):
        if not isinstance(op, dict):
            continue
        code = str(op.get("opNum") or "").strip()
        row = rows.get(code) if code else None
        if row is None or archive_key(code) in archived or _typed_by_hand(op, own, op_keys):
            continue
        # «Погонная» operation: the time per piece and the machine time come from the nodes (`linearTiming`, refreshed by
        # `enrich_linear_timing` anyway) — its tOp / tMachine are not brought, never listed without an effect.
        fields = ("tPrep",) if op.get("linearTiming") else NORM_FIELDS
        for name in fields:
            stored, given = op.get(name), generator_number(row.get(name))
            before, after = _number_of(stored), _number_of(given)
            if before is None or after is None or before == after:
                continue
            op[name] = given
            updates.append({"opKey": str(op.get("opKey") or ""), "index": index, "type": str(op.get("type") or ""),
                            "code": row["code"], "name": row["name"], "field": name, "old": str(stored), "new": given,
                            "record_id": str(row["record_id"])})
    if updates:
        # Who and when: the journal is read only now, for the rows whose norm differs.
        wanted = {str(row["record_id"]): row for row in refs.operation_norms
                  if any(str(row["record_id"]) == item.get("record_id") for item in updates)}
        edits = refs.norm_edits(list(wanted.values()))
        for item in updates:
            record_id = item.pop("record_id", None)
            if "at" not in item:
                edit = (edits.get(str(record_id)) or {}).get(item["field"]) or {}
                item.update(at=str(edit.get("at") or ""), by=str(edit.get("by") or ""))
        enriched[NORM_UPDATES_KEY] = updates
    return enriched


# «Погонная» операция БД.ОП (владелец 15.10.2026): время резки считается по узлам станка, как в расчётном листе цеха —
# на штуку L / «Скорость проката» + «Скорость работы инструмента» × «Кол-во операций инструмента». «Скорость проката»
# подписана в листе «сек/м», но делится на неё длина, т. е. это подача в м/с; ключ БД не переименовывается.
# Циклограмма (владелец 18.10): время — большее из ручных работ (взять + работы + снять ПФ) и машины, как в листе.
_LINEAR_COLUMNS = {
    "rollSpeed": "скорость проката", "toolSeconds": "скорость работы инструмента", "toolOps": "кол-во операций инструмента",
}
_MANUAL_COLUMNS = {"takeSeconds": "время ручных работ для взятия", "putSeconds": "время ручных работ для снятия"}


def _column(fields: Mapping[str, Any], prefix: str) -> str:
    for key, value in fields.items():
        if str(key).strip().lower().startswith(prefix):
            return str(value or "").strip()
    return ""


def operation_linear_timing(fields: Mapping[str, Any]) -> dict[str, str] | None:
    """Узлы станка строки БД.ОП, по которым ЭТК считает время резки; None — тип не «Погонный» или подача не задана
    (> 0): тогда время, как раньше, из «Время операции»."""
    if not _column(fields, "тип операции").lower().startswith("погон"):
        return None
    timing = {name: _column(fields, prefix) for name, prefix in _LINEAR_COLUMNS.items()}
    roll = decimal_or_none(timing["rollSpeed"])
    if roll is None or roll <= 0:
        return None
    manual = {name: _column(fields, prefix) for name, prefix in _MANUAL_COLUMNS.items()}
    # «Время ручных работ» без «для взятия / для снятия» — сами работы.
    manual["manualSeconds"] = next((str(value or "").strip() for key, value in fields.items()
                                    if str(key).strip().lower().startswith("время ручных работ")
                                    and not any(word in str(key).lower() for word in ("взяти", "сняти"))), "")
    return {**timing, **{name: value for name, value in manual.items() if value}}


def enrich_linear_timing(config: Mapping[str, Any], operations: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Copy of the config whose operations of a «Погонная» БД.ОП record (by `opNum`) carry `linearTiming` — the
    record's node speeds; an operation whose record lost them drops the key."""
    enriched = deepcopy(dict(config))
    timings: dict[str, dict[str, str] | None] = {}
    for fields in operations:
        code = str(fields.get("opNumber") or fields.get("Номер") or "").strip()
        if code and code not in timings:
            timings[code] = operation_linear_timing(fields)
    for op in enriched.get("ops") or []:
        if not isinstance(op, dict):
            continue
        op.pop("linearTiming", None)
        timing = timings.get(str(op.get("opNum") or "").strip())
        if timing:
            op["linearTiming"] = timing
    return enriched


def coax_hex_cell(fields: Mapping[str, Any]) -> str:
    """HEX матрицы обжима втулки экрана из строки БД.КОАКС: столбец, чьё имя начинается с «HEX» (свой столбец
    владельца «HEX обжима, мм»); пусто — не задан."""
    for key, value in fields.items():
        if str(key).strip().casefold().startswith("hex") and str(value or "").strip():
            return str(value).strip()
    return ""


def enrich_coax_hex(config: Mapping[str, Any], coax_rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Copy of the config whose coax ends (`coax.sideA` / `sideB`) carry `crimpHex` — the HEX of the БД.КОАКС row of that
    connector on that cable (the end's `wire`, else the assembly's cable). No row of the pair — the connector's rows on
    other cables only when they all give one HEX; otherwise no key, and the ETK says «HEX не задан — по чертежу разъёма»."""
    enriched = deepcopy(dict(config))
    coax = enriched.get("coax")
    if not isinstance(coax, dict):
        return enriched
    rows = list(coax_rows)

    def folded(value: object) -> str:
        return " ".join(str(value or "").casefold().split())

    cable = coax.get("cableArt") or coax.get("cableName") or ""
    for key in ("sideA", "sideB"):
        end = coax.get(key)
        if not isinstance(end, dict):
            continue
        end.pop("crimpHex", None)
        article = folded(end.get("article"))
        if not article:
            continue
        mine = [fields for fields in rows if folded(fields.get("coaxArticle") or fields.get("Артикул")) == article]
        wire = cable_key(end.get("wire") or cable)
        pair = [fields for fields in mine if wire and cable_key(fields.get("coaxWire") or fields.get("Провод")) == wire]
        values = {coax_hex_cell(fields) for fields in (pair or mine)}
        if len(values) == 1 and (value := next(iter(values))):
            end["crimpHex"] = value
    return enriched


COAX_DEPTH_COLUMN = "Заглубление контакта, мм"


def enrich_coax_depth(config: Mapping[str, Any], coax_rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Copy of the config whose coax ends carry `contactDepth` — «Заглубление контакта, мм» of the connector (owner
    19.10.2026: the distance from the body's front face to the contact, «0,38…1,14»). It belongs to the connector, not to
    the pair, so every row of the article must give the same value; none or a disagreement — no key, nothing is drawn."""
    enriched = deepcopy(dict(config))
    coax = enriched.get("coax")
    if not isinstance(coax, dict):
        return enriched
    rows = list(coax_rows)
    for key in ("sideA", "sideB"):
        end = coax.get(key)
        if not isinstance(end, dict):
            continue
        end.pop("contactDepth", None)
        article = " ".join(str(end.get("article") or "").casefold().split())
        if not article:
            continue
        values = {str(fields.get(COAX_DEPTH_COLUMN) or "").strip() for fields in rows
                  if " ".join(str(fields.get("coaxArticle") or fields.get("Артикул") or "").casefold().split()) == article}
        if len(values) == 1 and (value := next(iter(values))):
            end["contactDepth"] = value
    return enriched


COAX_END_DIAMETERS = ("d1", "d2", "d3")


def enrich_coax_diameters(config: Mapping[str, Any], dia_rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Copy of the config whose coax ends (`coax.sideA` / `sideB`) carry `d1`–`d3` of the assembly's CABLE only (owner
    16.10.2026: «разъём тянет L1–L3, а провод — свои данные»): the D-table row (СПР.КАБ · коаксиал and the cable's other
    names, `coax_dia_rows`) of `cableArt`, else `cableName` — the generator's `coaxCableDiaLookup_` key, the last row of
    a key wins as in `coaxDiaFromRecords`. A cable without a row — no D on the end (the ETK shows «—»), never the D a
    saved config took from the connector row."""
    enriched = deepcopy(dict(config))
    coax = enriched.get("coax")
    if not isinstance(coax, dict):
        return enriched
    index: dict[str, Mapping[str, Any]] = {}
    for row in dia_rows:
        first = next(iter(row.values()), "")
        if key := cable_key(first):
            index[key] = row
    row = index.get(cable_key(coax.get("cableArt") or coax.get("cableName") or ""))
    for side in ("sideA", "sideB"):
        end = coax.get(side)
        if not isinstance(end, dict):
            continue
        for name in COAX_END_DIAMETERS:
            value = str((row or {}).get(name.upper()) or "").strip()
            if value:
                end[name] = value
            else:
                end.pop(name, None)
    return enriched


def coax_customer_problem(config: Mapping[str, Any]) -> str | None:
    """Why the generator's «Норма заказчика (КД)» (`coax.vswrCustomer`) cannot be built from, in Russian; None — not set
    or readable. «Создать» and the scheme preview answer 422 with it."""
    coax = config.get("coax") if isinstance(config, Mapping) else None
    if not isinstance(coax, Mapping):
        return None
    try:
        customer_norm(coax.get("vswrCustomer"))
    except CustomerNormError as error:
        return str(error)
    return None


def enrich_coax_vswr_norm(
    config: Mapping[str, Any], coax_rows: Iterable[Mapping[str, Any]], cards: Iterable[CoaxCard],
    wire_rows: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Copy of the config whose coax assembly carries `coax.vswrNorm` — the VSWR acceptance norm from its components
    (owner 22.10.2026, `coax_vswr.vswr_norm`): «КСВ» / «Частота до, ГГц» of both connectors (БД.КОАКС), the loss of the
    cable card (`cableArt`, else `cableName`), the cable's «Частота до, ГГц» (its БД.ПРОВ row in `wire_rows`, else the
    card's rated frequency, else the top of its range; a cable without its own card — of its family card, owner
    01.12.2026), `cableLength`. Only an assembly with a connector
    on both ends has one; the key is dropped first and rebuilt, so a norm the references no longer give disappears.
    The generator's «Контроль КСВН» (`coax.vswrControl`) rides in the norm as `control: {mode, every}`; an assembly
    built before the setting has no `control` and its norm is as it was."""
    enriched = deepcopy(dict(config))
    coax = enriched.get("coax")
    if not isinstance(coax, dict):
        return enriched
    coax.pop("vswrNorm", None)
    ends = [(side, str(end.get("article") or "").strip()) for side, end in
            (("A", coax.get("sideA")), ("B", coax.get("sideB"))) if isinstance(end, Mapping)]
    if len(ends) != 2 or not all(article for _side, article in ends):
        return enriched
    cable = str(coax.get("cableArt") or coax.get("cableName") or "").strip()
    # The cable card: the one picked in the generator (`coax.cableCard`, owner 01.12.2026), else the BOM cable's own;
    # with neither, its family card bounds the band (#1084), its loss does not.
    cards = list(cards)
    card = assembly_cable_card(cards, coax)
    coax["vswrNorm"] = vswr_norm(ends, coax_rows, card, cable, coax.get("cableLength"), wire_rows,
                                 family=cable_family_card(cards, cable) if card is None and cable else None)
    # «Норма заказчика (КД)» технолога (владелец 23.10) — норма приёмки, по комплектующим — справочно. Сборка её
    # проверяет на входе (422), здесь нечитаемая не встречается; встретилась (старый конфиг) — норма по комплектующим.
    try:
        customer = customer_norm(coax.get("vswrCustomer"))
    except CustomerNormError:
        customer = None
    if customer is not None:
        coax["vswrNorm"] = with_customer_norm(coax["vswrNorm"], customer)
    control = vswr_control(coax.get("vswrControl"))
    if control:
        coax["vswrNorm"]["control"] = control
    return enriched


def wire_row_finder(rows: Iterable[Mapping[str, Any]]) -> Callable[[object], Mapping[str, Any] | None]:
    """The row of the cable bases for a card's wire name, for its terminal norm: the exact normalised mark only
    (`wire_marks`: the whole name, or the name without its colour); a name that only resembles a mark finds nothing."""
    by_key: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        if cable_key(row.get("Марка")):
            by_key.setdefault(cable_key(row.get("Марка")), []).append(row)
    marks = WireMarks([(key, str(found[0].get("Марка") or "")) for key, found in by_key.items()],
                      {key: [row.get("Цвет") for row in found] for key, found in by_key.items()})

    def find(label: object) -> Mapping[str, Any] | None:
        # Norms only from the exact normalised mark (+ the listed synonyms, a colour of the row); never the longest
        # leading words («КСПВГ 4x0,20 экран» is not «КСПВГ 4x0,20», review #1452).
        match = marks.find(label) if str(label or "").strip() else None
        return pick_wire_row(by_key[match.key], match.colour) if match and match.key else None
    return find


def enrich_terminal_norms(
    config: Mapping[str, Any], records: Iterable[TerminalRecord],
    gost_awg: Mapping[str, int] | None = None, wire_rows: Iterable[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """Return a copied generator config with terminal norms resolved per wire section.

    `gost_awg` is the workshop ГОСТ section → AWG map («Сечения AWG ↔ мм²»). A wire whose name gives no section
    («ПВВС 4x0,35мм, черный») takes it from its row of the cable bases `wire_rows` (`row_wire_section`: the row's AWG,
    else the AWG of exactly its section, said in the section label) — 13.12.2026.

    What is judged is the crimp, not the wire (22.12.2026): the wires that share a contact (`double` with `perTerm`,
    `doublePins`) are one section, the sum of theirs (`_crimps`). A joint without a norm keeps its `bySection` row, without a
    number and, where its wires are not known, with an empty section: the ETK warns of it by that row.
    `gaps` (`etk_derive.NORM_GAPS_KEY`) — why a crimp has no norm of its own: [{section, reason, wires}], one warning of the
    ETK each (`etk_builder._norm_gap_words`; the reasons — `references.technology`, `NO_ROW` … `PAIRING_DIFFERS`). `section`
    is that of the `bySection` row; "" — unknown (one wire of unknown section has no row at all). `joint` — several wires in
    one contact. For the words: `range` — the maker's, `nearest` — the listed section nearest to a joint inside it (of
    `ambiguous_entry` — what the differing norms are given for), or
    `listed` — the only wires the maker gives a norm for, together;
    `rows` — the articles of `ambiguous_row`; `proposed` — the core section the cable's name states, for its row in the
    base, never for a norm. No gap — no key. It stands beside `bySection`, whose rows the ETK copies into the operation's fields, and the generator's
    comparison leaves it out: a card that only learns the reason gets no revision. An operation without `opKey` (an older
    card) has none: such a card knows its operations by the whole recipe, this norm included (`project_cards.
    operation_aliases`) — one more key and the next
    revision stops at «нужна проверка технолога».
    """
    enriched = deepcopy(dict(config))
    terminal_records = tuple(records)
    operations = enriched.get("ops")
    if not isinstance(operations, list):
        return enriched
    find_row = wire_row_finder(wire_rows)

    for operation in operations:
        if not isinstance(operation, dict):
            continue
        for stale in ("terminalNorm", "terminalNormB"):
            operation.pop(stale, None)  # rebuilt below from the current records; none found — none left
        if operation.get("type") not in CRIMP_TYPES:
            continue
        # A cut that crimps both ends («Обе стороны») carries side В as `epB`: its norm goes to `terminalNormB`.
        sides = (("ep", "terminalNorm"), ("epB", "terminalNormB")) if operation.get("type") == "cutWireCrimp" else (("ep", "terminalNorm"),)
        for endpoint_key, norm_key in sides:
            _enrich_side(operation, operation.get(endpoint_key), norm_key, terminal_records, gost_awg, find_row)
    return enriched


def _whole(value: object) -> int:
    """A count of the recipe («2», 2.0, 3) — at least 1."""
    number = _number_of(value)
    return max(1, int(number)) if number is not None else 1


def _contacts(value: object) -> list[int]:
    """«1, 2, 3», «1-10» → the contact of every conductor in turn; a contact named twice holds two of them."""
    found: list[int] = []
    for first, last in re.findall(r"(\d+)(?:\s*[-–]\s*(\d+))?", str(value or "")):
        start, end = int(first), int(last or first)
        found.extend(range(start, end + 1) if start <= end < start + 200 else [start])
    return found


def _conductors(
    operation: Mapping[str, Any], wires: Sequence[Mapping[str, Any]], labels: Sequence[str],
) -> list[list[tuple[int, int | None]]]:
    """Per connector end the operation crimps: its conductors, each as (its row in `wires`, its contact or None). A row is
    `qty` × `cores` conductors, their contacts are in `pins`. An operation «× N» (equal ends, `epIds`) keeps its own table
    `groupEnds`, a row per wire of an end; −1 — a wire of that table the operation does not have."""
    table = [row for row in operation.get("groupEnds") or [] if isinstance(row, Mapping)]
    if table:
        ends: dict[str, list[tuple[int, int | None]]] = {}
        for row in table:
            name = str(row.get("wire") or "").strip()
            index = labels.index(name) if name in labels else -1
            ends.setdefault(str(row.get("epId") or ""), []).extend(
                (index, contact) for contact in _contacts(row.get("pin")) or [None])
        return list(ends.values())
    pins = operation.get("pins") if isinstance(operation.get("pins"), list) else []
    found: list[tuple[int, int | None]] = []
    for index, wire in enumerate(wires):
        contacts: list[int | None] = list(_contacts(pins[index])) if index < len(pins) else []
        contacts += [None] * (_whole(wire.get("qty")) * _whole(wire.get("cores")) - len(contacts))
        found.extend((index, contact) for contact in contacts)
    return [found]


def _double_terminals(
    ends: Sequence[Sequence[tuple[int, int | None]]], names: Sequence[str], per: int, listed_ends: bool,
) -> tuple[list[list[int]], str]:
    """The wires of every terminal of a double crimp (`per` in each), or the reason they are not known (coordinator
    22.12.2026). The contacts say who meets whom when every wire has one. Without them it is known where the card can mean
    one thing only: the wires all fit one terminal; they are all of one row; or each row is one wire — and they divide
    evenly: then the sheet's list decides, the next `per` rows are one terminal (`etk_builder._double_crimp_rows`). And a
    norm is given only for what the fitter reads there: contacts, or a table of equal ends, that pair the wires otherwise
    than the sheet lists them — `PAIRING_DIFFERS`, until the sheet lists the terminals by contacts."""
    terminals: list[list[int]] = []
    said = listed_ends
    lines = {tuple(sorted(names[start:start + per])) for start in range(0, len(names), per)} if len(names) > 1 else set()
    for conductors in ends:
        own = [index for index, _contact in conductors]
        held: dict[int | None, list[int]] = {}
        for index, contact in conductors:
            held.setdefault(contact, []).append(index)
        if len(names) == 1:  # one row: the sheet lists no pairs, its wires can only meet each other
            lines.add((names[0],) * min(per, len(own)))
        if None not in held:
            terminals.extend(held.values())
            said = True
        elif len(own) <= per and len(held) <= 2:  # at most one contact is said, and it contradicts nothing
            terminals.append(own)
        elif set(held) == {None} and len(own) % per == 0 and len(set(own)) in (1, len(own)):
            terminals.extend(own[start:start + per] for start in range(0, len(own), per))
        else:
            return [], PAIRING_UNKNOWN
    if said and {tuple(sorted(names[index] if index >= 0 else "" for index in terminal)) for terminal in terminals} != lines:
        return [], PAIRING_DIFFERS
    return terminals, ""


def _crimps(
    operation: Mapping[str, Any], endpoint: Mapping[str, Any], wires: Sequence[Mapping[str, Any]], labels: Sequence[str],
    sections: Sequence[WireSection],
) -> list[tuple[WireSection, tuple[str, ...]]]:
    """(section, wires) of what every contact of the end is crimped on. Usually a wire each. `double` — `perTerm` wires in
    each terminal; `doublePins` — the contacts that hold two, by `pins`. Where the card does not say which wires meet, their
    joint is unknown (`WireSection.unknown`) — never the norm of one wire, nor of a pair nobody crimps."""
    doubled = {pin for pin in endpoint.get("doublePins") or [] if type(pin) is int and pin > 0}
    if not endpoint.get("double") and not doubled:
        return [(section, (label,)) for label, section in zip(labels, sections)]

    def names_of(indexes: Iterable[int]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(labels[index] for index in indexes if index >= 0))

    def crimp(indexes: Sequence[int]) -> tuple[WireSection, tuple[str, ...]]:
        return joint_wire_section([sections[index] if index >= 0 else WireSection() for index in indexes]), names_of(indexes)

    ends = [conductors for conductors in _conductors(operation, wires, labels) if conductors]
    if endpoint.get("double"):
        per, listed_ends = max(2, _whole(endpoint.get("perTerm"))), bool(operation.get("groupEnds"))
        # What the sheet prints of a wire: its name and length; the table of equal ends knows the name only.
        printed = labels if listed_ends else [f"{label}|{wire.get('length') or ''}" for label, wire in zip(labels, wires)]
        terminals, reason = _double_terminals(ends, printed, per, listed_ends) if ends else ([], "")
        return [(WireSection(wires=per, unknown=reason), names_of(range(len(labels))))] if reason else [crimp(item) for item in terminals]

    found: list[tuple[WireSection, tuple[str, ...]]] = []
    for conductors in ends:
        held: dict[int | None, list[int]] = {}
        for index, contact in conductors:
            held.setdefault(contact, []).append(index)
        joints = {contact: held[contact] for contact in doubled if len(held.get(contact, ())) > 1}
        # A doubled contact whose wires are not all said: they are among those without a contact, and none of these is known
        # to be alone in its own.
        unsaid = {None, *(doubled - set(joints))} if None in held and set(joints) != doubled else set()
        for index, contact in conductors:
            if contact in joints:
                found.append(crimp(joints.pop(contact)))
            elif contact not in unsaid and not (contact in doubled and len(held[contact]) > 1):
                found.append(crimp([index]))
        if unsaid:
            found.append((WireSection(wires=2, unknown=PAIRING_UNKNOWN), names_of(index for index, contact in conductors if contact in unsaid)))
    return found


def _unknown_sections(
    crimps: Iterable[tuple[WireSection, tuple[str, ...]]], unknown: set[str], row_value: bool,
) -> list[dict[str, Any]]:
    """The gaps of the crimps with a wire of unknown section, by the wires to blame (`unknown`). A cable whose name states its
    core section — apart, with the section to propose for its row. `row_value` — the operation shows the row's own number,
    given there without a section, and the reason says so (never beside a joint: `resolve_terminal`)."""
    found: dict[tuple[str, str, bool], list[str]] = {}
    for section, wires in crimps:
        if section.copper or section.unknown not in ("", NO_SECTION):
            continue
        for wire in [wire for wire in wires if wire in unknown] or wires:
            proposed = WireSection(mm2=stated_core_section(wire)).label if wire in unknown else ""
            reason = SECTION_UNCONFIRMED if row_value else SECTION_FROM_NAME if proposed else NO_SECTION
            found.setdefault((reason, proposed, section.wires > 1), []).append(wire)
    return [{"section": "", "reason": reason, "wires": [wire for wire in dict.fromkeys(wires) if wire],
             **({"proposed": proposed} if proposed else {}), **({"joint": True} if joint else {})}
            for (reason, proposed, joint), wires in found.items()]


def _enrich_side(
    operation: dict[str, Any], endpoint: object, norm_key: str, terminal_records: tuple[TerminalRecord, ...],
    gost_awg: Mapping[str, int] | None, find_row: Callable[[object], Mapping[str, Any] | None] = lambda _label: None,
) -> None:
    if not isinstance(endpoint, Mapping):
        return
    article = str(endpoint.get("termArt") or endpoint.get("termName") or "").strip()
    wires = operation.get("wires")
    if not article or not isinstance(wires, list):
        return
    wires = [wire for wire in wires if isinstance(wire, Mapping)]
    labels = tuple(str(wire.get("art") or wire.get("name") or "") for wire in wires)

    def section_of(wire: Mapping[str, Any], label: str) -> WireSection:
        section = wire_section(label, gost_awg)
        if section.label:
            return section
        row = find_row(wire.get("art")) or find_row(wire.get("name"))
        return row_wire_section(row, gost_awg) if row is not None else section
    sections = tuple(section_of(wire, label) for wire, label in zip(wires, labels))
    if endpoint.get("fold"):
        # A core folded under the contact is crimped as a doubled cross-section.
        sections = tuple(fold_wire_section(section, gost_awg) for section in sections)
    # The ETK names each contact's norms per end: which wires a section row crimps and the contact's strip length.
    candidates = matching_terminal_records(terminal_records, article)
    crimps = _crimps(operation, endpoint, wires, labels, sections)
    resolution = resolve_terminal(terminal_records, article, tuple(section for section, _wires in crimps), gost_awg)
    by_key = {section.key: section for section, _wires in crimps if section.key}

    def section_strip(key: str, found: bool) -> str:
        section = by_key.get(key)
        record = terminal_record_for_section(candidates, section) if section else None
        if record is None and section is not None and (section.wires > 1 or found):
            # The strip is the contact's, whatever is crimped into it: a joint without a norm keeps it, a wire its list names has it.
            own = {row.strip.strip() for row in candidates} - {""}
            return own.pop() if len(own) == 1 else ""
        return record.strip.strip() if record else ""

    def section_wires(key: str) -> list[str]:
        return list(dict.fromkeys(wire for section, crimped in crimps if section.key == key for wire in crimped if wire))
    gaps = [{"section": item.section, "reason": item.reason, "wires": section_wires(item.key),
             **{name: value for name, value in (
                 ("joint", by_key[item.key].wires > 1), ("range", item.range), ("nearest", item.nearest), ("listed", item.listed),
                 ("rows", list(resolution.rivals) if item.reason == AMBIGUOUS_ROW else [])) if value}}
            for item in resolution.by_section if item.reason not in ("", NO_SECTION)]
    gaps += _unknown_sections(crimps, {label for label, section in zip(labels, sections) if not section.label}, resolution.row_value)
    operation[norm_key] = {
        "applicator": resolution.applicator,
        "crimpHeight": resolution.crimp_height,
        "pullForce": resolution.pull_force,
        "bySection": [
            {
                "section": item.section,
                "crimpHeight": item.crimp_height,
                "pullForce": item.pull_force,
                "applicator": item.applicator,
                "rangeOnly": item.range_only,
                "found": item.found,
                "wires": section_wires(item.key),
                "strip": section_strip(item.key, item.found),
                # Outside the maker's table (owner 10.12.2026): what is calculated and from what — only then the keys.
                **({"crimpHeightFrom": item.height_from, "crimpHeightNote": item.height_note} if item.calculated else {}),
                **({"crimpHeightThinner": True} if item.calculated and item.height_thinner else {}),
                **({"pullForceNote": item.pull_note} if item.pull_note else {}),
            }
            for item in resolution.by_section
        ],
        **({etk_derive.NORM_GAPS_KEY: gaps} if gaps and operation.get("opKey") else {}),
    }


# What this module and the reference rules it uses decide reaches the ETK document: a change in them alone must still
# trigger the refresh check of the stored cards (review #1452).
etk_derive.register_builder_modules(sys.modules[__name__], wire_marks_rules, technology_rules)
