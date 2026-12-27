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
from collections.abc import Callable, Container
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
    TECH_SNAPSHOT_SCHEMA_VERSION, CrimpedWire, SharedContact, TerminalRecord, WireSection, fold_wire_section, lookup_keys, matching_terminal_records,
    resolve_terminal, row_wire_section, shared_row, terminal_record_for_section, wire_section, wires_by_contact,
)
from app.modules.references import technology as technology_rules, wire_marks as wire_marks_rules
from app.modules.references.wire_marks import WireMarks, finish_mismatch
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import CRIMP_TYPES, ROTARY_CUTS, WIRE_REFERENCE_KEY, WIRE_SIMILAR_KEY, clean_material_name, vswr_control
from app.modules.techcards.etk_derive import ACCEPTED_NORMS_KEY, NORM_UPDATES_KEY
from app.shared import article_key as article_key_rules
from app.shared.persistence import AuditEventRow
from app.modules.techcards.operation_cards import resolve_template_id
from app.modules.techcards.etk_heat_shrink import (
    LEFT_OUT, is_shrink, kvt_passport_series, left_out_ids, match_shrink_material, material_association, missing_requirement, requirement_summary,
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
    # `_reference_id` of the rows of `heat_shrink_rows` in the archive (`_shrink_match`). Not part of the stamp: what a stored card
    # reads does not depend on them.
    archived_shrinks: frozenset[str] = frozenset()
    # Places in `terminal_rows` of the archived terminals that a row of another article stands beside under one key (`_archived_rivals`): only
    # there the archive decides which row a card takes. Part of the stamp only when there are such.
    archived_terminals: tuple[int, ...] = ()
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
        return tuple(TerminalRecord.from_fields(fields, archived=place in self.archived_terminals) for place, fields in enumerate(self.terminal_rows))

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
        if self.archived_terminals:
            parts["archived_terminals"] = self.archived_terminals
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


def _archived_rivals(records: Sequence[Any], shelved: Container[Any]) -> tuple[int, ...]:
    """Places of the archived terminals that share a key of the lookup with a row of another article."""
    places = [place for place, record in enumerate(records) if record.id in shelved]
    if not places:
        return ()
    terminals = [TerminalRecord.from_fields(record.fields) for record in records]
    named: dict[str, set[str]] = {}
    for terminal in terminals:
        for key in lookup_keys(terminal):
            named.setdefault(key, set()).add(terminal.article.casefold().strip())
    return tuple(place for place in places if any(len(named[key]) > 1 for key in lookup_keys(terminals[place])))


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
        archived_shrinks = frozenset(map(str, shelved)) & {row["_reference_id"] for row in heat_shrink_rows}
        if not metadata or metadata["schema_version"] != TECH_SNAPSHOT_SCHEMA_VERSION:
            # The wire Ø come from the cable bases, not from the snapshot: the ETK gets them even without it.
            return Refs(None, gauges=gauges, hookups=hookups, wire_rows=wire_rows,
                        equipment_models=equipment_models, template_tools=template_tools, heat_shrink_rows=heat_shrink_rows,
                        archived_shrinks=archived_shrinks)
        terminal_records = resolvable_records(as_if(uow.tech_operations.list(tab=TERMINAL_TABS, query="", limit=10_000)), shelved)
        terminal, archived_terminals = _rows(terminal_records), _archived_rivals(terminal_records, shelved)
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
        terminal_rows=terminal, archived_terminals=archived_terminals, gost_awg=MappingProxyType(dict(gost_awg)), equipment=equipment, operations=operations,
        gauges=gauges, hookups=hookups, wire_rows=wire_rows, coax_rows=coax_rows, dia_rows=dia_rows,
        coax_cards=coax_cards, equipment_models=equipment_models, template_tools=template_tools, heat_shrink_rows=heat_shrink_rows,
        archived_shrinks=archived_shrinks,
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
    refs: Refs | None = None, *, norms: bool = False, stored: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """The config «Создать техкарты» builds from, with terminal norms from the references snapshot, and the
    snapshot stamp for the ETK. Without a current snapshot wire Ø, equipment identity and material temperatures
    are still enriched; the technology stamp is None.
    `refs` (from `load_refs`) is used as given — a batch loads it once; without it the references are read here.
    `norms` — the time norms of БД.ОП replace the stored ones the technologist did not set (`enrich_operation_norms`):
    only the ETK refresh asks for it; the generator sends the norms of its own form. The norms a norm pass already issued
    (`ACCEPTED_NORMS_KEY` of the card's inputs) are applied first, whatever `norms` says.
    `stored` — the document of a card that is only re-derived (the ETK refresh): its tubes are read as they were when it was
    built, whatever went to the archive or came back since; without it the build is a new one."""
    config = apply_accepted_norms(config)
    if refs is None:
        if references_factory is None:
            return dict(config), None
        refs = load_refs(references_factory, coax=isinstance(config.get("coax"), Mapping))
    if refs.snapshot is None:
        enriched = enrich_wire_diameters(config, refs.hookups, refs.gauges, refs.wire_rows)
        enriched = enrich_equipment(enriched, refs.equipment_models, refs.template_tools)
        return enrich_shrink_temperatures(enriched, refs.heat_shrink_rows, refs.archived_shrinks, stored), None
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
    enriched = enrich_shrink_temperatures(enriched, refs.heat_shrink_rows, refs.archived_shrinks, stored)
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


def _material_key(material: object) -> tuple[str, str]:
    material = material if isinstance(material, Mapping) else {}
    article, name = str(material.get("article") or "").strip(), clean_material_name(material.get("name"))
    return article, "" if name == article else name  # as the builder writes it into the document


def _stored_requirements(document: Mapping[str, Any]) -> dict[tuple[str, str], list[Mapping[str, Any]]]:
    """(article, name) of a tube → what a stored document says of it."""
    result: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for operation in document.get("operations") or ():
        for item in ((operation.get("fields") or {}).get("shrinkRequirements") or ()) if isinstance(operation, Mapping) else ():
            if isinstance(item, Mapping):
                result.setdefault(_material_key(item.get("material")), []).append(item)
    return result


def _own_archived(found: Sequence[Mapping[str, Any]], archived: Container[str], stored: Iterable[Mapping[str, Any]]) -> set[str]:
    """Ids of the archived rows among `found` that a stored card was built from: the ones its requirement names by id. Several
    rows of one exact name left no ids there. Then an archived row is the card's only for what the live ones do not account for:
    one row for each temperature entry the requirement lists beyond theirs; with one common temperature — while fewer than two
    live rows are left."""
    own: set[str] = set()
    shelved = [row for row in found if row.get("_reference_id") in archived]
    live = [_shrink_evidence(row) for row in found if row.get("_reference_id") not in archived]
    for item in stored if shelved else ():
        ids = {str(part["reference_id"]) for part in (item, *(item.get("candidates") or ())) if part.get("reference_id")}
        left, temperature = list(item.get("evidence") or ()), item.get("temperature") or {}
        if ids:
            own |= ids
        elif left:
            for evidence in live:
                if evidence in left:
                    left.remove(evidence)
            for row in shelved:
                if (evidence := _shrink_evidence(row)) in left:
                    left.remove(evidence)
                    own.add(row["_reference_id"])
        elif temperature and len(live) < 2:
            own |= {row["_reference_id"] for row in shelved
                    if all(value == "" or _shrink_evidence(row).get(key) == value for key, value in temperature.items())}
    return own


def _says_the_same(requirement: Mapping[str, Any], stored: Mapping[str, Any]) -> bool:
    """The two requirements of one tube say the same: the evidence in any order, the archived rows left out aside."""
    def plain(item: Mapping[str, Any]) -> dict[str, Any]:
        return {**{key: value for key, value in item.items() if key not in ("material", LEFT_OUT)},
                "evidence": sorted(json.dumps(part, sort_keys=True, default=str) for part in item.get("evidence") or ())}
    return plain(requirement) == plain(stored)


def _row_name(row: Mapping[str, Any]) -> str:
    article = str(row.get("Артикул") or "").strip()
    known = ", ".join(filter(None, (str(row.get("Производитель") or "").strip(), f"арт. {article}" if article else "")))
    return f"«{str(row.get('Наименование') or article).strip()}»" + (f" ({known})" if known else "")


def _left_out_note(out: Container[str], rows: Iterable[Mapping[str, Any]], found: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """`LEFT_OUT` of a requirement: which archived rows the card is built without, and what it takes instead."""
    gone = [row for row in rows if row.get("_reference_id") in out]
    names = ", ".join(dict.fromkeys(map(_row_name, gone)))
    taken = ", ".join(dict.fromkeys(map(_row_name, found)))
    return {"ids": sorted(row["_reference_id"] for row in gone),
            "text": f"трубка {names} в архиве — {f'взята {taken}' if taken else 'другой подходящей в базе нет'}"}


def _shrink_match(material: Mapping[str, str], rows: tuple[Mapping[str, Any], ...], archived: Container[str],
                  stored: Sequence[Mapping[str, Any]] = (),
                  ) -> tuple[str, list[Mapping[str, Any]], frozenset[str]]:
    """(`match_shrink_material`, the archived rows left out). An archived tube is not offered: the match is asked again without
    the archived rows it gave, until it gives none. A new card reads one only when it names the tube exactly and no active row
    has that name. `stored` — what the document of a card that is there says of this tube: it leaves out what it was built
    without, reads an archived row only if it was built from it (`_own_archived`), and never takes another one instead."""
    out = frozenset(record_id for item in stored for record_id in left_out_ids(item))
    first = None
    while True:
        resolution, found = match_shrink_material(material, tuple(row for row in rows if row.get("_reference_id") not in out))
        first = first or (resolution, found)
        own = _own_archived(found, archived, stored)
        shelved = {row["_reference_id"] for row in found if row.get("_reference_id") in archived} - own
        if not shelved:
            break
        out |= shelved
    if not stored and first[0] == "exact" and resolution != "exact":
        return (*first, frozenset())
    return resolution, found, out


def enrich_shrink_temperatures(
    config: Mapping[str, Any], rows: Iterable[Mapping[str, Any]], archived: Container[str] = frozenset(),
    stored: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve catalog identity before temperature; freeze the selected series and its provenance. `archived` — ids of the
    rows «В архив»; a new card leaves them out (`_shrink_match`) and writes which into the requirement (`LEFT_OUT`). `stored` —
    the document of a card that is there: it reads its tubes as when it was built, so neither «В архив» nor «Вернуть» changes
    it; a tube the document does not know is read as in a new card."""
    enriched = deepcopy(dict(config))
    rows = tuple(rows)
    known = _stored_requirements(stored or {})

    def match(material: Mapping[str, str]) -> tuple[str, list[Mapping[str, Any]], frozenset[str]]:
        return _shrink_match(material, rows, archived, known.get(_material_key(material), ()))

    def resolve(material: Mapping[str, str]) -> dict[str, Any]:
        resolution, found, out = match(material)
        result = requirement(material, resolution, found)
        if not out and not any(row.get("_reference_id") in archived for row in found):
            return result
        stored_items = known.get(_material_key(material), ())
        if (same := next((item for item in stored_items if _says_the_same(result, item)), None)) is not None:
            return {**deepcopy(dict(same)), "material": dict(material)}  # an archived row is near, the card stays byte for byte
        if out:
            said = next((item[LEFT_OUT] for item in stored_items if left_out_ids(item) == out), None)
            result[LEFT_OUT] = deepcopy(said) or _left_out_note(out, rows, found)
        return result

    def requirement(material: Mapping[str, str], resolution: str, found: list[Mapping[str, Any]]) -> dict[str, Any]:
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


def typed_by_hand(op: Mapping[str, Any], own: Mapping[str, Any], op_keys: set[str]) -> bool:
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
    time the technologist typed in the form (`typed_by_hand`) wins over an issued norm."""
    accepted = config.get(ACCEPTED_NORMS_KEY) if isinstance(config, Mapping) else None
    if not accepted:
        return config
    result = deepcopy(dict(config))
    ops = [op for op in result.get("ops") or [] if isinstance(op, dict)]
    own = manual_times(result) or {}
    op_keys = {str(op.get("opKey")) for op in ops if op.get("opKey")}
    twins = Counter((str(op.get("opNum") or "").strip(), str(op.get("type") or "")) for op in ops if not op.get("opKey"))
    for index, op in enumerate(result.get("ops") or []):
        if not isinstance(op, dict) or typed_by_hand(op, own, op_keys):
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
        if row is None or archive_key(code) in archived or typed_by_hand(op, own, op_keys):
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
            _enrich_side(operation, operation.get(endpoint_key), norm_key, terminal_records, gost_awg, find_row,
                         topology=enriched.get("topologyVersion") is not None)
    return enriched


def _pieces(value: object) -> int:
    """A quantity of a card, «2» or 2.0; none given — 1; one that does not read — 0."""
    text = str("" if value is None else value).strip().replace(",", ".")
    return int(float(text)) if re.fullmatch(r"\d+(?:\.0+)?", text) else 0 if text else 1


_CONTACT = re.compile(r"[^\W\d_]{0,2}\d{1,4}[^\W\d_]{0,2}|[^\W\d_]{1,2}")  # «12», «A1», «B»; «—» and words name none


def _contacts(value: object) -> list[str]:
    """«1, 2, 3», «1-4» → every contact by itself."""
    found: list[str] = []
    for item in map(str.strip, str(value or "").split(",")):
        ends = re.fullmatch(r"(\d{1,4})\s*[-–]\s*(\d{1,4})", item)
        found += [str(number) for number in range(int(ends[1]), int(ends[2]) + 1)] if ends else [item] if _CONTACT.fullmatch(item) else []
    return found


def _crimped(
    operation: Mapping[str, Any], endpoint: Mapping[str, Any], wires: Sequence[Mapping[str, Any]], labels: Sequence[str], sections: Sequence[WireSection], *, own_pins: bool,
) -> list[tuple[WireSection | SharedContact, tuple[str, ...]]]:
    """What every contact of the end holds, with the names of its wires (`technology.wires_by_contact`): decided wire by wire (coordinator 26.12.2026). The card marks a shared contact
    by `double` (the whole end, `perTerm` in each), by `doublePins` and, on a topology, by nothing but the same contact named twice — in `pins`, or at one end of the table of equal
    ends (`groupEnds`). `pins` are those of the operation's own end. No shared contact — the wires as the operation lists them."""
    rule = {"per": max(2, _pieces(endpoint.get("perTerm") or 2)) if endpoint.get("double") else 1, "doubled": tuple(str(pin) for pin in endpoint.get("doublePins") or ())}
    none_here = [any(re.fullmatch(r"0+(?:[.,]0+)?", str(wire.get(key)).strip()) for key in ("qty", "cores")) for wire in wires]  # of the cable only the screen comes here
    counts = [0 if none else max(1, _pieces(wire.get("qty")) * _pieces(wire.get("cores"))) for wire, none in zip(wires, none_here)]
    table = [(str(row.get("epId") or "").strip(), str(row.get("wire") or "").strip(), tuple(_contacts(row.get("pin")))) for row in operation.get("groupEnds") or () if isinstance(row, Mapping)]
    pins = operation.get("pins") if own_pins and isinstance(operation.get("pins"), list) else []
    ends: dict[str, list[tuple[str, CrimpedWire]]] = {}
    if table:
        known = dict(zip(reversed([label.strip() for label in labels]), reversed(sections)))
        silent = Counter(name for _end, name, contacts in table if not contacts)  # a row that names no contact: the wires of the name that are left, evenly
        left = Counter()
        for label, count in zip(labels, counts):
            left[label.strip()] += count
        for _end, name, contacts in table:
            left[name] -= len(contacts)
        for end, name, contacts in table:
            ends.setdefault(end, []).append((name, CrimpedWire.named(name, known.get(name, WireSection()), len(contacts) or max(1, left[name] // silent[name]), contacts)))
    else:
        ends[""] = [(label, CrimpedWire.named(label, section, count, _contacts(pins[place]) if place < len(pins) else ()))
                    for place, (label, section, count) in enumerate(zip(labels, sections, counts))]
    held = [(contact, tuple(own[place][0] for place in places)) for own in ends.values() for contact, places in wires_by_contact([wire for _name, wire in own], **rule)]
    return held if any(isinstance(contact, SharedContact) for contact, _names in held) else [(section, (label,)) for section, label in zip(sections, labels)]


def _one_wire_per_contact(operation: Mapping[str, Any], endpoint: Mapping[str, Any], wires: Sequence[Mapping[str, Any]], *, own_pins: bool, topology: bool) -> bool:
    """The card proves that every terminal of this end holds one wire. Two wires in one contact are marked by `double` / `doublePins` only
    on a simple card; on a topology («Сложная сборка») the generator writes nothing but the same contact twice in `pins`, and nothing at
    all where an operation does not carry them. So this asks for a proof and is no list of what a shared contact looks like (coordinator
    23.12.2026): every wire has its contact and no contact is named twice; in «× N» every end has one wire; without contacts — only a
    card that marks a shared terminal itself."""
    if endpoint.get("double") or endpoint.get("doublePins"):
        return False
    conductors = [_pieces(wire.get("qty")) * _pieces(wire.get("cores")) for wire in wires]
    if not conductors or not all(conductors):
        return False
    rows, pins = operation.get("groupEnds"), operation.get("pins")
    if rows or operation.get("epIds"):
        ends = [str(row.get("epId") or "").strip() if isinstance(row, Mapping) else "" for row in rows or ()]
        return all(ends) and len(ends) == len(set(ends)) == sum(conductors)
    if not pins:
        return not topology
    contacts = [str(item or "").split(",") for item in pins] if own_pins and isinstance(pins, list) else []
    named = [contact.strip() for item in contacts for contact in item]
    return ([len(item) for item in contacts] == conductors and all(contact.isdecimal() for contact in named)
            and len(named) == len({int(contact) for contact in named}))


def _enrich_side(
    operation: dict[str, Any], endpoint: object, norm_key: str, terminal_records: tuple[TerminalRecord, ...],
    gost_awg: Mapping[str, int] | None, find_row: Callable[[object], Mapping[str, Any] | None] = lambda _label: None, *, topology: bool = False,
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
    # Several wires in one contact are judged together (`_crimped`). By another decimal sign the terminal is found only where every contact is proven to hold one wire: it would bring
    # an applicator and a strip length into issued cards that have none (coordinator 23. and 26.12.2026).
    any_sign = _one_wire_per_contact(operation, endpoint, wires, own_pins=norm_key == "terminalNorm", topology=topology)
    crimped = _crimped(operation, endpoint, wires, labels, sections, own_pins=norm_key == "terminalNorm")
    resolution = resolve_terminal(terminal_records, article, tuple(held for held, _names in crimped), any_sign=any_sign)
    # The ETK names each contact's norms per end: which wires a section row crimps and the contact's strip length.
    candidates = matching_terminal_records(terminal_records, article, any_sign=any_sign)
    by_label = {held.label: held for held, _names in crimped if held.label}

    def section_strip(label: str) -> str:
        held = by_label.get(label)
        record = shared_row(candidates, held) if isinstance(held, SharedContact) else terminal_record_for_section(candidates, held) if held else None
        return record.strip.strip() if record else ""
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
                "wires": list(dict.fromkeys(name for held, names in crimped if held.label == item.section for name in names if name)),
                "strip": section_strip(item.section),
                # Outside the maker's table (owner 10.12.2026): what is calculated and from what — only then the keys.
                **({"crimpHeightFrom": item.height_from, "crimpHeightNote": item.height_note} if item.calculated else {}),
                # Several wires in one contact, none of the base's entries names them: the height for their copper together (coordinator 26.12.2026).
                **({"crimpHeightSum": item.summed, "crimpHeightNote": item.height_note} if item.summed else {}),
                **({"crimpHeightThinner": True} if item.calculated and item.height_thinner else {}),
                **({"pullForceNote": item.pull_note} if item.pull_note else {}),
                # Why the base's cells give this wire nothing (`technology.cell_gap`): said by the warning — only then the key.
                **({"gap": item.gap} if item.gap else {}),
            }
            for item in resolution.by_section
        ],
        **({"gap": resolution.gap} if resolution.gap else {}),
        # Rows of several articles stand under this one: the warning names them — only then the key.
        **({"rivals": list(resolution.rivals)} if resolution.rivals else {}),
    }


# What this module and the reference rules it uses decide reaches the ETK document: a change in them alone must still
# trigger the refresh check of the stored cards (review #1452).
etk_derive.register_builder_modules(sys.modules[__name__], wire_marks_rules, technology_rules, article_key_rules)
