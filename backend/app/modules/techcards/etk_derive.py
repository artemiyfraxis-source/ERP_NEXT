"""A stored ETK card rebuilt from its inputs (owner, 19.10.2026: a reference or rule change issues a new revision of
every affected card by itself, keeping the technologist's hand edits).

`derive` is a pure function: the raw generator config (`inputs`), the technologist's overrides and the library
templates give the document. It touches no database — the references enrichment comes in as a callable, the templates
as a list. `builder_hash` and `derived_hash` tell whether a stored card is still what the builder gives today;
`document_diff` says, in the owner's words, what a new derivation changed.

Overrides (what a rebuild must keep), stored by the card:
    {"operations": {operation_key: {"base_template_version": str, "operation": {the operation as edited}}},
     "route": {"blocks": [{"key", "name", "final", "kit"?, "ops": [operation_key, …]}],
               "edges": [{"from", "to", "per_unit", "item"?}]}}
`operation_key` is `code::op:<opKey>::side` for generator recipes with opKey, otherwise `code::connector::side` (project_cards).
Legacy keys migrate using the previous document's aligned recipe. The route is the ПФ scheme cut by hand, its blocks naming
operations by key instead of by place, so it survives a rebuild that moves the operations."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from difflib import SequenceMatcher
from functools import lru_cache
import hashlib
import inspect
import json
import re
from types import ModuleType
from typing import Any

from app.shared import crimp_norm
from app.shared.crimp_norm import heights_text, notes_text

from . import etk_builder, etk_heat_shrink, etk_live, etk_marking, etk_wording, operation_cards, project_cards
from .domain import pf_split, route as route_domain
from .etk_builder import NOT_ACCEPTABLE, _route_ops, build_etk
from .etk_live import VIEW_KEYS, stamp_templates
from .etk_wording import end_letters_of
from .operation_cards import OperationCardTemplate
from .project_cards import (
    TechcardValidationError, operation_key, operation_aliases, resolved_operation_key, with_hand_edit, hand_edit_letter_warnings,
    migrated_overrides,
)

NO_INPUTS = "no_inputs"
BUILD_FAILED = "build_failed"
MISSING_OPERATION = "missing_operation"
TEMPLATE_CHANGED = "template_changed"
ROUTE_NOT_APPLIED = "route_not_applied"
THERMAL_OVERRIDE = "thermal_override"
NO_INPUTS_MESSAGE = "нет входных данных для пересборки"

# The modules whose code decides what `build_etk` and `stamp_templates` give (`etk_wording` — the step words and the
# wire-end letters of a card with `endLetters`, 22.12.2026).
_BUILDER_MODULES = (crimp_norm, etk_builder, etk_heat_shrink, etk_live, etk_marking, etk_wording, operation_cards, project_cards, pf_split,
                    route_domain)
# The modules outside techcards whose code decides what the build gets (the references enrichment: `techcard_build`, the
# wire lookup and the section rules — review #1452). They register themselves (`register_builder_modules`): this module
# may not import them across the module boundary.
_FEEDING_MODULES: list[ModuleType] = []


def register_builder_modules(*modules: ModuleType) -> None:
    """Count `modules` in `builder_hash`: a deploy that changes only them still triggers the refresh check."""
    for module in modules:
        if module not in _FEEDING_MODULES:
            _FEEDING_MODULES.append(module)
            builder_hash.cache_clear()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


@lru_cache(maxsize=1)
def builder_hash() -> str:
    """A stable hash of the builder's source (line endings normalised, so Windows and the server agree): a deploy that
    changes the builder changes it, and every stored card is then due for a check."""
    digest = hashlib.sha256()
    for module in (*_BUILDER_MODULES, *sorted(_FEEDING_MODULES, key=lambda item: item.__name__)):
        digest.update(module.__name__.encode("utf-8"))
        digest.update(inspect.getsource(module).replace("\r\n", "\n").encode("utf-8"))
    return digest.hexdigest()[:16]


def derived_hash(
    inputs: Mapping[str, Any] | None, overrides: Mapping[str, Any] | None, refs_stamp: object,
    template_versions: Mapping[str, str] | None, builder: str,
) -> str:
    """What the derived document depends on: the inputs, the overrides, the references stamp, the versions of the
    templates and the builder. Equal hash — equal document, nothing to reissue."""
    payload = _canonical([inputs or {}, overrides or {}, refs_stamp, dict(template_versions or {}), builder])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def _conflict(kind: str, message: str, key: str = "") -> dict[str, str]:
    return {"kind": kind, "operation_key": key, "message": message}


def _key(op: Mapping[str, Any]) -> str | None:
    try:
        return operation_key(dict(op))
    except TechcardValidationError:
        return None


def _label(op: Mapping[str, Any]) -> str:
    """«Операция 3 «Опрессовка терминалов» — X4»: the operation as the journal names it (the same wording as a hand
    edit's, `application.operation_label`) — its number, its title without the «CODE | » prefix (else the card name),
    the connector unless it is a bare positional number. The code is never part of it (walkthrough 21.12, TC-07)."""
    position = str(op.get("position") or "").strip()
    card = op.get("card") if isinstance(op.get("card"), Mapping) else {}
    title = str(op.get("title") or card.get("name") or "").strip()
    title = title.split(" | ", 1)[-1].strip() if " | " in title else title
    connector = str(op.get("connector") or "").strip()
    named = f"Операция {position}" if position else "Операция"
    if title:
        named += f" «{title}»"
    if (connector and not connector.split(" · ")[-1].isdigit() and connector not in title
            and connector.upper() not in _SIDE_MARKS):
        named += f" — {connector}"
    return named


_SIDE_MARKS = frozenset({"A", "B", "А", "В", "Б"})  # a side as the connector: the title already says «(А)»


def derive(
    inputs: Mapping[str, Any] | None, overrides: Mapping[str, Any] | None,
    enrich: Callable[[Mapping[str, Any]], Mapping[str, Any]], templates: Sequence[OperationCardTemplate],
    *, operation_library_commit: str = "", technology_source: Mapping[str, Any] | None = None,
    previous_document: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """(document, conflicts). `inputs` — the raw generator config, not enriched; `enrich` — config → config (the
    references norms); the builder and the template stamp follow, then the overrides. An override whose operation is
    gone is returned in `conflicts`, never dropped. A card without inputs cannot be derived: (None, [no_inputs])."""
    if not isinstance(inputs, Mapping) or not inputs:
        return None, [_conflict(NO_INPUTS, NO_INPUTS_MESSAGE)]
    overrides = overrides if isinstance(overrides, Mapping) else {}
    try:
        document = project_cards.with_operation_fingerprints(stamp_templates(build_etk(
            enrich(deepcopy(dict(inputs))), templates, operation_library_commit=operation_library_commit,
            technology_source=technology_source,
        ), templates))
        aliases = operation_aliases(previous_document, document)
        # Inputs backfill also derives saved edits/routes without a previous snapshot.
        # A matching position/fingerprint is insufficient when the target is not unique.
        edits, route = overrides.get("operations"), overrides.get("route")
        saved_keys = set(edits) if isinstance(edits, Mapping) else set()
        if isinstance(route, Mapping):
            for block in route.get("blocks") or []:
                if isinstance(block, Mapping):
                    saved_keys.update(block.get("ops") or [])
        saved_targets = {aliases.get(key, key) for key in saved_keys}
        counts = Counter(op.get("operation_fingerprint") for op in document["operations"])
        for op in document["operations"]:
            fingerprint = op.get("operation_fingerprint")
            if operation_key(op) in saved_targets and fingerprint and counts[fingerprint] > 1:
                raise TechcardValidationError(
                    "Несколько операций имеют одну смысловую идентичность — требуется проверка технолога")
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, TechcardValidationError) as error:
        return None, [_conflict(BUILD_FAILED, f"сборка не удалась: {error}")]
    conflicts: list[dict[str, str]] = []
    if aliases:
        document["operation_key_aliases"] = aliases
    document = _apply_operations(document, overrides.get("operations"), conflicts)
    document = _apply_route(document, overrides.get("route"), conflicts)
    # The technologist's «Принято как есть» survives an automatic rebuild — with its original who/when — while its
    # warning is still there; one whose warning is gone goes with it (`valid_accepted`).
    return with_accepted(document, accepted_warnings(previous_document)), conflicts


def _apply_operations(document: dict[str, Any], edits: object, conflicts: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(edits, Mapping) or not edits:
        return document
    operations = list(document["operations"])
    index_by_key = {_key(op): index for index, op in enumerate(operations)}
    versions = (document.get("source") or {}).get("templates") or {}
    kept: list[int] = []
    for key, edit in edits.items():
        edited = edit.get("operation") if isinstance(edit, Mapping) else None
        index = index_by_key.get(resolved_operation_key(key, document))
        if index is None:
            conflicts.append(_conflict(
                MISSING_OPERATION, "операции, которую правил технолог, в пересобранной карте больше нет", key))
            continue
        if not isinstance(edited, Mapping):
            continue
        base = operations[index]
        fingerprint = edited.get("operation_fingerprint")
        if fingerprint and fingerprint != base.get("operation_fingerprint"):
            conflicts.append(_conflict(
                MISSING_OPERATION, f"{_label(base)}: сохранённая правка относится к другой операции", key))
            continue
        template_id = str(base.get("template_id") or "").strip()
        base_version = str(edit.get("base_template_version") or "")
        if base_version and template_id in versions and versions[template_id] != base_version:
            conflicts.append(_conflict(
                TEMPLATE_CHANGED, "шаблон операции изменился после правки технолога — правка оставлена как была", key))
        operations[index] = with_hand_edit({name: value for name, value in edited.items() if name not in VIEW_KEYS}, base)
        kept.append(index)
        previous = (edited.get("fields") or {}).get("shrinkRequirements") if isinstance(edited.get("fields"), Mapping) else None
        if previous and isinstance(operations[index].get("fields"), dict):
            operations[index]["fields"]["shrinkRequirements"] = deepcopy(previous)  # what the edited steps were written with
        if etk_heat_shrink.refresh_override(operations[index], base):
            conflicts.append(_conflict(THERMAL_OVERRIDE, etk_heat_shrink.THERMAL_REVIEW, key))
    left = hand_edit_letter_warnings(operations, sorted(kept))
    return {**document, "operations": operations, **({"warnings": [*(document.get("warnings") or []), *left]} if left else {})}


def _apply_route(document: dict[str, Any], stored: object, conflicts: list[dict[str, str]]) -> dict[str, Any]:
    if not isinstance(stored, Mapping) or not stored.get("blocks"):
        return document
    positions = {_key(op): index for index, op in enumerate(document["operations"], start=1)}
    raw_blocks = []
    missing = False
    for block in stored["blocks"]:
        if not isinstance(block, Mapping):
            continue
        ops = [positions.get(resolved_operation_key(key, document)) for key in block.get("ops") or []]
        for key, position in zip(block.get("ops") or [], ops):
            if position is None:
                missing = True
                conflicts.append(_conflict(MISSING_OPERATION, "операции, на которой построен ПФ, в карте больше нет", str(key)))
        raw_blocks.append({**block, "ops": [position for position in ops if position is not None]})
    if missing:
        return document

    try:
        ops, final_name, quantity = _route_ops(document, strict=False)
        route = route_domain.parse_route({**stored, "blocks": raw_blocks}, ops, final_name, manual=True)
        if (document.get("build_config") or {}).get("mode") == "coax":
            pf_split.validate_coax_finishing(route, ops)
        route = replace(route, generated=stored.get("source") == "generated")
        totals = route_domain.route_totals(route, {op.position: op.minutes for op in ops}, quantity,
                            unknown_positions={op.position for op in ops if op.unknown_time})
        return {**document, "route": route_domain.route_json(route, totals)}
    except (route_domain.RouteError, AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        conflicts.append(_conflict(ROUTE_NOT_APPLIED, f"схема ПФ, нарезанная вручную, не подошла: {error}"))
        return document


def route_override(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The hand-cut ПФ scheme of a stored document in the override form (blocks name operations by key); None — no
    manual scheme, or its blocks name places the operations do not have."""
    route = document.get("route") if isinstance(document, Mapping) else None
    operations = document.get("operations") if isinstance(document, Mapping) else None
    if not isinstance(route, Mapping) or route.get("source") != "manual" or not isinstance(operations, list):
        return None
    keys = [_key(op) if isinstance(op, Mapping) else None for op in operations]
    blocks = []
    for block in route.get("blocks") or []:
        try:
            names = [keys[int(position) - 1] for position in block["ops"]]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
        if None in names:
            return None
        blocks.append({name: block[name] for name in ("key", "name", "final", "kit", "components") if name in block}
                      | {"ops": names})
    return {"source": "manual", "blocks": blocks, "edges": deepcopy(list(route.get("edges") or []))}


# ── The diff: what a new derivation changed, for the owner's journal ──

def _text(value: object) -> str:
    if isinstance(value, Mapping):
        return "; ".join(f"{key}: {_text(item)}" for key, item in value.items() if _text(item))
    if isinstance(value, (list, tuple)):
        return "\n".join(part for part in (_text(item) for item in value) if part)
    return "" if value is None else str(value).strip()


def _row(row: object) -> str:
    return " — ".join(str(value).strip() for value in row.values() if str(value or "").strip()) \
        if isinstance(row, Mapping) else _text(row)


def _rows(rows: object) -> str:
    return "\n".join(part for part in (_row(row) for row in rows or []) if part) if isinstance(rows, list) else ""


def _steps(card: object) -> str:
    steps = card.get("steps") if isinstance(card, Mapping) else None
    return "\n".join(
        f"{number}. {_text(step.get('text'))}" + (f" ({_text(step['tolerance'])})" if _text(step.get("tolerance")) else "")
        for number, step in enumerate(steps or [], start=1) if isinstance(step, Mapping))


def _tooling(card: object) -> str:
    tooling = card.get("tooling") if isinstance(card, Mapping) else None
    return "\n".join(
        " — ".join(part for part in (_text(tool.get("section")), _text(tool.get("name")), _text(tool.get("program")), _text(tool.get("parameters")))
                   if part) for tool in tooling or [] if isinstance(tool, Mapping))


def _tool_inventories(card: object) -> dict[tuple[str, ...], list[str]]:
    tooling = card.get("tooling") if isinstance(card, Mapping) else None
    numbers: dict[tuple[str, ...], list[str]] = {}
    for tool in tooling or []:
        if isinstance(tool, Mapping):
            key = tuple(_text(tool.get(field)) for field in ("section", "name", "program", "parameters"))
            numbers.setdefault(key, []).append(_text(tool.get("inventory_number")))
    return numbers


def _field_depth(op: Mapping[str, Any]) -> str:
    fields = op.get("fields") if isinstance(op.get("fields"), Mapping) else {}
    end = fields.get("coaxEnd") if isinstance(fields.get("coaxEnd"), Mapping) else {}
    return _text(fields.get("contactDepth")) or _text(end.get("contactDepth"))


def _other_fields(op: Mapping[str, Any]) -> dict[str, Any]:
    fields = op.get("fields") if isinstance(op.get("fields"), Mapping) else {}
    rest = {key: value for key, value in fields.items() if key != "contactDepth"}
    end = rest.get("coaxEnd")
    if isinstance(end, Mapping):
        rest["coaxEnd"] = {key: value for key, value in end.items() if key != "contactDepth"}
    return rest


def _vswr_norm(op: Mapping[str, Any]) -> str:
    """The «Контроль КСВН» norm of an operation in one line — «≤ 1,99 в 1…12400 МГц», «норма заказчика ≤ 1,5 в
    700…2700 МГц», «не определена в 1…6000 МГц»: a revision that moves the band or the limit says so in its own row
    (owner 01.12.2026), not only inside the step text. No norm — ''."""
    fields = op.get("fields") if isinstance(op.get("fields"), Mapping) else {}
    return _norm_line(fields.get("coaxVswrNorm"))


def _norm_line(norm: object) -> str:
    """A coax norm in one line (`_vswr_norm`); no norm — ''."""
    if not isinstance(norm, Mapping) or not norm:
        return ""
    band = list(norm.get("bandMhz") or []) if isinstance(norm.get("bandMhz"), (list, tuple)) else []
    band += [None, None]
    low = etk_builder._format(band[0], 2) if band[0] is not None else "?"
    high = etk_builder._format(band[1], 2) if band[1] is not None else "?"
    if norm.get("status") == "ok" and norm.get("vswrMax") is not None:
        head = (f"норма заказчика ≤ {etk_builder._format(norm['vswrMax'], 3)}" if norm.get("source") == "customer"
                else f"≤ {etk_builder._norm_text(norm['vswrMax'])}")
    else:
        head = "не определена"
    return f"{head} в {low}…{high} МГц"


# ── How a change reads (walkthrough 21.12, TC-07): what is COMPARED stays the readers of `_FIELDS` (a revision is issued
# exactly when it was before); what is SHOWN is Russian — times in units, only the changed steps, named parameters. ──

TIME_FIELD = "Норма времени"
STEPS_FIELD = "Ход операции"
PARAMS_FIELD = "Параметры операции"
# The generator config's list of norms the operations reference (БД.ОП) gave an issued card instead of the stored ones
# (`techcard_build.enrich_operation_norms`): [{opKey, index, type, code, name, field, old, new, at, by}]. Owned by that
# enricher, rebuilt every run; the journal reads it for «why», the generator's comparison ignores it.
NORM_UPDATES_KEY = "operationNormsFromReference"
# The norms a norm pass issued, kept in the card's `inputs` (written with the revision, `techcard_build.accept_norms`):
# [{opKey, index, type, code, field, value}]. Every later derive starts from them — with the pass on or off — so an issued
# norm never goes back to the stored one (review of #1536). The generator's comparison ignores it.
ACCEPTED_NORMS_KEY = "operationNormsAccepted"
NORM_WHY = "изменена в справочнике операций"
_TIME_PARTS = (("setup_seconds", "tPrep", "подготовка"), ("operation_seconds", "tOp", "на шт."),
               ("machine_seconds", "tMachine", "машинное"))


def _seconds(value: object) -> Decimal | None:
    text_ = str(value if value is not None else "").strip().replace(",", ".").replace(" ", "")
    if not text_:
        return None
    try:
        number = Decimal(text_)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _number(value: Decimal) -> str:
    text_ = format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f").rstrip("0").rstrip(".")
    return (text_ or "0").replace(".", ",")


def seconds_text(value: object) -> str:
    """Seconds in Russian units: «3,5 с», «1 мин 30 с», «30 мин», «4 ч 13 мин 10 с»; not a number — as given, empty —
    «не задано». Up to a minute to the hundredth of a second, above it to the whole second."""
    seconds = _seconds(value)
    if seconds is None:
        return str(value).strip() if str(value if value is not None else "").strip() else "не задано"
    if seconds < 60:
        return f"{_number(seconds)} с"
    whole = int(seconds.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    hours, rest = divmod(whole, 3600)
    minutes, rest = divmod(rest, 60)
    return " ".join(part for part in (f"{hours} ч" if hours else "", f"{minutes} мин" if minutes else "",
                                      f"{rest} с" if rest else "") if part)


def _batch_seconds(op: Mapping[str, Any]) -> Decimal | None:
    rows = [row for row in op.get("time") or [] if isinstance(row, Mapping)]
    minutes = [_seconds(row.get("norm")) for row in rows]
    if not rows or any(item is None for item in minutes):
        return None
    return sum(minutes, Decimal(0)) * 60  # type: ignore[arg-type]


def _times_parts(op: Mapping[str, Any]) -> dict[str, Decimal]:
    times = op.get("times") if isinstance(op.get("times"), Mapping) else {}
    return {key: number for key, _source, _name in _TIME_PARTS if (number := _seconds(times.get(key))) is not None}


def _time_text(op: Mapping[str, Any]) -> str:
    """«подготовка 30 мин; на шт. 3,5 с; на партию 4 ч 13 мин»: the norm of an operation as the ETK header gives it."""
    times = op.get("times") if isinstance(op.get("times"), Mapping) else {}
    parts = []
    for key, _source, name in _TIME_PARTS:
        if key == "operation_seconds":
            name = str(times.get("each_label") or name)
        if str(times.get(key) or "").strip():
            parts.append(f"{name} {seconds_text(times.get(key))}")
    rows = [row for row in op.get("time") or [] if isinstance(row, Mapping)]
    if rows:
        batch = _batch_seconds(op)
        parts.append(f"{times.get('batch_label') or 'на партию'} {seconds_text(batch) if batch is not None else 'не задано'}")
    return "; ".join(parts)


def _times_differ(old: Mapping[str, Any], new: Mapping[str, Any]) -> bool:
    """The seconds of the header (setup, per piece, machine) differ in number, both sides given. A side without the
    value (older documents) or the same number written otherwise («6.00» / «6») is no change."""
    left, right = _times_parts(old), _times_parts(new)
    return any(left[key] != right[key] for key in left.keys() & right.keys())


def header_time_diff(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[dict[str, str]]:
    """The header time of an operation where `document_diff` is silent on purpose (rows per batch the same, no norm brought in)."""
    left, right = _time_text(old), _time_text(new)
    if left == right or _rows(old.get("time")) != _rows(new.get("time")):
        return []
    return [{"operation_key": _key(new) or "", "label": _label(new), "field": TIME_FIELD, "old": left, "new": right}]


def _step_list(card: object) -> list[str]:
    steps = card.get("steps") if isinstance(card, Mapping) else None
    return [_text(step.get("text")) + (f" ({_text(step['tolerance'])})" if _text(step.get("tolerance")) else "")
            for step in steps or [] if isinstance(step, Mapping)]


def _step_change(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[str, str]:
    """Only the changed steps of «Ход операции»: «Шаг 3: …» before and after; a new step — «Шаг 4: нет» before, a removed
    one — «Шаг 5: убран» after."""
    before, after = _step_list(old.get("card")), _step_list(new.get("card"))
    left: list[str] = []
    right: list[str] = []
    for kind, i1, i2, j1, j2 in SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if kind == "equal":
            continue
        for offset in range(max(i2 - i1, j2 - j1)):
            i, j = i1 + offset, j1 + offset
            if i < i2 and j < j2:
                left.append(f"Шаг {i + 1}: {before[i]}")
                right.append(f"Шаг {j + 1}: {after[j]}")
            elif i < i2:
                left.append(f"Шаг {i + 1}: {before[i]}")
                right.append(f"Шаг {i + 1}: убран")
            else:
                left.append(f"Шаг {j + 1}: нет")
                right.append(f"Шаг {j + 1}: {after[j]}")
    return "\n".join(left), "\n".join(right)


# «Параметры операции» by name: the builder's `fields` keys in the owner's words (a key without a name of its own is
# «прочие параметры»); the inner keys of a value likewise, an inner key without a name shows its value only.
_PARAM_LABELS = {
    "lengthKd": "длина по КД", "cutTolerance": "допуск резки", "tubeLen": "длина трубки", "tubeName": "трубка",
    "strip": "зачистка", "shield": "экран", "twist": "свивка", "coax": "разделка коаксиала, сторона А",
    "coaxB": "разделка коаксиала, сторона В", "coaxEnd": "конец коаксиала", "coaxParts": "детали коаксиала",
    "coaxStripSides": "стороны разделки", "finishedLength": "длина готового изделия", "lPlusA": "L+ стороны А",
    "lPlusB": "L+ стороны В", "coaxMarks": "маркировка", "marks": "маркировка", "markPlaces": "места меток",
    "serial": "заводской номер", "coaxFakraPrep": "подготовка FAKRA", "connColor": "цвет разъёма",
    "laserMark": "лазерная маркировка", "markMedia": "носитель маркировки", "compression": "компрессионный разъём",
    "crimpHex": "HEX обжима", "coaxVswrControl": "контроль КСВН", "collet": "цанговый контакт",
    "crimpedPin": "обжимной центральный контакт", "machine": "станок", "noTooling": "без оснастки",
    "markPhase": "этап маркировки", "wires": "провода", "pinout": "распиновка", "links": "соединения",
    "crimpEnds": "концы под опрессовку", "cutCrimp": "резка с опрессовкой", "applicator": "аппликатор",
    "crimpHeight": "высота обжима", "pullForce": "усилие отрыва", "crimpBySection": "нормы обжима по сечениям",
    "groupEnds": "группы концов", "lace": "увязка", "pot": "заливка", "shieldBundle": "пучок экранов",
    "trunkGap": "отступы трубки на стволе", "shrinkMaterials": "материал трубки", "shrinkRequirements": "температура усадки",
    "shrinkReview": "проверка усадки", "perItem": "на изделие", "physicalEnds": "концы", "tubePlacement": "место трубки",
    "spliceIds": "сростки", "housing": "корпус",
}
_VALUE_LABELS = {
    "a": "сторона А", "b": "сторона В", "lenA": "длина А", "lenB": "длина В", "cable": "кабель", "connector": "разъём",
    "connectorType": "тип разъёма", "d1": "D1", "d2": "D2", "d3": "D3", "l1": "L1", "l2": "L2", "l3": "L3", "lPlus": "L+",
    "lMinus": "L−", "gender": "пол", "pinType": "контакт", "side": "сторона", "model": "модель", "inventory": "инв. №",
    "name": "наименование", "art": "артикул", "qty": "кол-во", "length": "длина", "count": "кол-во", "pitch": "шаг",
    "pairs": "пары", "note": "примечание", "places": "мест", "material": "материал", "section": "сечение",
    "text": "текст", "kind": "вид", "end": "конец", "ends": "концы",
}


# Words the builder writes as values (`markPhase`): shown in Russian; any other Latin identifier («cut», «resolved») is a
# machine word and is not shown.
_VALUE_WORDS = {"install": "монтаж", "print": "печать"}
_MACHINE_WORD = re.compile(r"[A-Za-z][A-Za-z_]*")


def _param_value(value: object) -> str:
    """A parameter's value in words: inner keys by their Russian names, an inner key without one and machine words left
    out (never a bare key or an English word)."""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, Mapping):
        parts = []
        for key, item in value.items():
            label = _VALUE_LABELS.get(str(key))
            shown = _param_value(item) if label else ""
            if shown:
                parts.append(f"{label} {shown}")
        return ", ".join(parts)
    if isinstance(value, (list, tuple)):
        return "; ".join(part for part in (_param_value(item) for item in value) if part)
    text_ = "" if value is None else str(value).strip()
    if text_ in _VALUE_WORDS:
        return _VALUE_WORDS[text_]
    return "" if _MACHINE_WORD.fullmatch(text_) and text_ not in _LATIN_VALUES else text_


_LATIN_VALUES = frozenset({"A", "B", "D1", "D2", "D3", "L1", "L2", "L3", "HEX", "SMA", "BNC", "TNC", "FAKRA", "HFM"})


TUBE_FIELD = "Трубка в архиве"


def _param_changes(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """(field, before, after) per changed parameter, by its Russian name; a change only in the order of the keys —
    one «Параметры операции» line."""
    left, right = _other_fields(old), _other_fields(new)
    changes = []
    others = 0
    for key in dict.fromkeys([*left, *right]):
        if _text(left.get(key)) == _text(right.get(key)):
            continue
        label = _PARAM_LABELS.get(str(key))
        if key == "shrinkRequirements" and (tube := etk_heat_shrink.left_out_change(left.get(key), right.get(key))):
            changes.append((TUBE_FIELD, *tube[:2]))
            if tube[2]:
                continue
        before, after = _param_value(left.get(key)), _param_value(right.get(key))
        if key == "crimpHeight" and any(notes_text(side.get("crimpEnds")) for side in (left, right)):  # a height that carries a mark is not shown without it
            before, after = (heights_text(side.get(key), side.get("crimpEnds")) for side in (left, right))
        if label is None or before == after:
            others += 1  # a key without a Russian name, or a change only in what is not shown
        else:
            changes.append((f"{PARAMS_FIELD}: {label}", before or "нет", after or "нет"))
    if others:
        changes.append((f"{PARAMS_FIELD}: прочие параметры", "", f"изменено: {others}"))
    return changes or [(PARAMS_FIELD, "прежние", "изменены")]


# (Russian label, how the text is read from an operation); the order is the order of the journal.
_FIELDS: tuple[tuple[str, Callable[[Mapping[str, Any]], str]], ...] = (
    ("Результат", lambda op: _rows(op.get("result"))),
    # The operation's own caption («маркировка по чертежу», the connector article): builder output the ETK header shows.
    ("Подпись операции", lambda op: _text(op.get("connector"))),
    ("Принимает", lambda op: _rows(op.get("semis"))),
    ("Комплектующие", lambda op: _rows(op.get("components"))),
    (TIME_FIELD, lambda op: _rows(op.get("time"))),
    (STEPS_FIELD, lambda op: _steps(op.get("card"))),
    ("Инструмент", lambda op: _tooling(op.get("card"))),
    ("Безопасность", lambda op: _text((op.get("card") or {}).get("safety") if isinstance(op.get("card"), Mapping) else "")),
    ("Брак", lambda op: _text((op.get("card") or {}).get("defects") if isinstance(op.get("card"), Mapping) else "")),
    ("Заглубление контакта", _field_depth),
    ("Норма КСВН", _vswr_norm),
    (PARAMS_FIELD, lambda op: _text(_other_fields(op))),
)


def norm_updates(document: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The reference norms a derived document took instead of the stored ones (`NORM_UPDATES_KEY` of its config)."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    raw = config.get(NORM_UPDATES_KEY) if isinstance(config, Mapping) else None
    return [dict(item) for item in raw or [] if isinstance(item, Mapping)]


def _update_of(op: Mapping[str, Any], updates: Sequence[Mapping[str, Any]], field: str) -> Mapping[str, Any] | None:
    """The reference norm update of this ETK operation and generator field: by the generator's opKey, an operation
    without one by its place in the config (`_aligned_recipe`: same position and type)."""
    for item in updates:
        if item.get("field") != field:
            continue
        if op.get("opKey") and item.get("opKey"):
            if str(op["opKey"]) == str(item["opKey"]):
                return item
        elif (str(op.get("position") or "") == str(int(item.get("index") or 0) + 1)
              and str(op.get("type") or "") == str(item.get("type") or "")):
            return item
    return None


def _has_update(op: Mapping[str, Any], updates: Sequence[Mapping[str, Any]]) -> bool:
    return any(_update_of(op, updates, source) is not None for _key, source, _name in _TIME_PARTS)


def norm_why(item: Mapping[str, Any]) -> str:
    """«изменена в справочнике операций 21.12.2026, Иванов И.» (date and who only when the journal has them)."""
    when = str(item.get("at") or "").strip()
    try:
        when = datetime.fromisoformat(when).strftime("%d.%m.%Y") if when else ""
    except ValueError:
        pass
    return ", ".join(part for part in (f"{NORM_WHY} {when}".strip(), str(item.get("by") or "").strip()) if part)


def _norm_lines(old: Mapping[str, Any], new: Mapping[str, Any], updates: Sequence[Mapping[str, Any]], key: str,
                label: str) -> list[dict[str, str]]:
    """«Норма времени»: «подготовка 30 мин» → «подготовка 25 мин — изменена в справочнике операций 21.12.2026, Иванов И.»
    for each header time of the operation that changed because the operations reference changed it. Only a time the
    document really changed (a technologist's override keeps its own) and only when every changed time is explained;
    otherwise [] — the plain «Норма времени» line."""
    if not updates:
        return []
    left, right = _times_parts(old), _times_parts(new)
    changed = [part for part in _TIME_PARTS if part[0] in left and part[0] in right and left[part[0]] != right[part[0]]]
    lines = []
    for times_key, source, name in changed:
        item = _update_of(new, updates, source)
        if item is None or _seconds(item.get("new")) != right[times_key]:
            return []
        lines.append({"operation_key": key, "label": label, "field": TIME_FIELD,
                      "old": f"{name} {seconds_text(left[times_key])}",
                      "new": f"{name} {seconds_text(right[times_key])} — {norm_why(item)}"})
    if lines and _rows(old.get("time")) != _rows(new.get("time")):
        batch_old, batch_new = _batch_seconds(old), _batch_seconds(new)
        lines.append({"operation_key": key, "label": label, "field": TIME_FIELD,
                      "old": f"на партию {seconds_text(batch_old) if batch_old is not None else 'не задано'}",
                      "new": f"на партию {seconds_text(batch_new) if batch_new is not None else 'не задано'}"})
    return lines


def is_norm_change(item: Mapping[str, Any]) -> bool:
    """A journal line saying a time norm came from the operations reference (`_norm_lines`)."""
    return item.get("field") == TIME_FIELD and f" — {NORM_WHY}" in str(item.get("new") or "")


def _route_text(document: Mapping[str, Any]) -> str:
    route = document.get("route")
    blocks = route.get("blocks") if isinstance(route, Mapping) else None
    return "\n".join(f"{block.get('label') or block.get('key')}: {block.get('name')}, операции {block.get('ops')}"
                     for block in blocks or [] if isinstance(block, Mapping))


def _by_key(document: Mapping[str, Any] | None) -> dict[str, Mapping[str, Any]]:
    operations = document.get("operations") if isinstance(document, Mapping) else None
    return {key: op for op in operations or [] if isinstance(op, Mapping) and (key := _key(op)) is not None}


# The assembly's norm of a card without a «Контроль КСВН» operation lives only at the document level
# (`document["coaxVswrNorm"]`) — the ВАЦ bench and the passport read it there (`coax_vswr_api.etk_norm`), review #1124.
DOCUMENT_NORM_FIELD = "Норма КСВН сборки"


def _operations_carry_norm(document: Mapping[str, Any] | None) -> bool:
    operations = document.get("operations") if isinstance(document, Mapping) else None
    return any(isinstance(op, Mapping) and _vswr_norm(op) for op in operations or ())


def document_norm_line(document: Mapping[str, Any] | None,
                       norm_loss: Callable[[Mapping[str, Any]], float | None] | None = None) -> str:
    """The acceptance part of the document-level coax norm in one line: the `_vswr_norm` text plus the loss limit
    («; затухание ≤ 1,4 дБ») when `norm_loss` gives one. Reference-only fields (attenuation table, loss per metre, S21,
    connector frequencies) are not in it. No norm — ''."""
    norm = document.get("coaxVswrNorm") if isinstance(document, Mapping) else None
    line = _norm_line(norm)
    if line and norm_loss is not None:
        loss = norm_loss(norm)
        if loss is not None:
            line += f"; затухание ≤ {etk_builder._format(loss, 2)} дБ"
    return line


END_LETTERS_FIELD = "Буквы концов"


def _end_letters_text(document: Mapping[str, Any] | None) -> str:
    """«А/Б» — the card names its ends by `endLetters`; «А/В» — the old letters."""
    config = document.get("build_config") if isinstance(document, Mapping) else None
    return "А/Б" if end_letters_of(config if isinstance(config, Mapping) else None) else "А/В"


def document_diff(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None, *,
                  norm_loss: Callable[[Mapping[str, Any]], float | None] | None = None) -> list[dict[str, str]]:
    """What differs between two documents of one card: [{operation_key, label, field, old, new}], `field` in Russian.
    The volatile stamps (`source`, `edited`, view keys, the schema version, operation places) are ignored.
    A card whose operations carry no coax norm (no «Контроль КСВН»: control «не проверять» or not set) compares the
    acceptance part of its document-level `coaxVswrNorm` instead (`document_norm_line`; `norm_loss` — the assembly's loss
    limit, dB, of a norm): a stored card without that key is computed live and is not revised for it."""
    before, after = _by_key(old), _by_key(new)
    updates = norm_updates(new)
    changes: list[dict[str, str]] = []
    for key in dict.fromkeys([*before, *after]):
        op_old, op_new = before.get(key), after.get(key)
        label = _label(op_new or op_old or {})
        if op_old is None or op_new is None:
            changes.append({"operation_key": key, "label": label, "field": "Операция",
                            "old": "" if op_old is None else "есть", "new": "" if op_new is None else "есть"})
            continue
        explained = _norm_lines(op_old, op_new, updates, key, label)
        for field, read in _FIELDS:
            left, right = read(op_old), read(op_new)
            if field == TIME_FIELD:
                # The header seconds alone count only where a reference norm was brought in (the norm pass): otherwise
                # the rule is the old one — the per-batch rows (an older builder's header never issues a revision).
                if left == right and not (_has_update(op_new, updates) and _times_differ(op_old, op_new)):
                    continue
                if explained:
                    changes.extend(explained)
                else:
                    changes.append({"operation_key": key, "label": label, "field": field,
                                    "old": _time_text(op_old), "new": _time_text(op_new)})
                continue
            if left == right:
                continue
            if field == STEPS_FIELD:
                left, right = _step_change(op_old, op_new)
            if field == PARAMS_FIELD:
                changes.extend({"operation_key": key, "label": label, "field": name, "old": before, "new": after}
                               for name, before, after in _param_changes(op_old, op_new))
                continue
            changes.append({"operation_key": key, "label": label, "field": field, "old": left, "new": right})
        old_numbers = _tool_inventories(op_old.get("card"))
        new_numbers = _tool_inventories(op_new.get("card"))
        for tool, numbers in old_numbers.items():
            # Match the same tool (and occurrence), keeping empty slots: older documents did not store
            # inventory numbers. Merely enriching them must never issue a revision after deployment.
            for left, right in zip(numbers, new_numbers.get(tool, [])):
                if left and right and left != right:
                    changes.append({"operation_key": key, "label": label, "field": "Инв. номер",
                                    "old": left, "new": right})
    left, right = _route_text(old or {}), _route_text(new or {})
    if left != right:
        changes.append({"operation_key": "", "label": "Схема ПФ", "field": "Схема ПФ", "old": left, "new": right})
    letters_old, letters_new = _end_letters_text(old), _end_letters_text(new)
    if letters_old != letters_new:
        # A card moved to the letters А/Б (or back): named once, whatever its steps say.
        changes.append({"operation_key": "", "label": "Карта", "field": END_LETTERS_FIELD, "old": letters_old, "new": letters_new})
    warnings_old = _text((old or {}).get("warnings"))
    warnings_new = _text((new or {}).get("warnings"))
    if warnings_old != warnings_new:
        changes.append({"operation_key": "", "label": "Карта", "field": "Предупреждения сборки",
                        "old": warnings_old, "new": warnings_new})
    if (isinstance((old or {}).get("coaxVswrNorm"), Mapping) and (old or {}).get("coaxVswrNorm")
            and not _operations_carry_norm(old) and not _operations_carry_norm(new)):
        left, right = document_norm_line(old, norm_loss), document_norm_line(new, norm_loss)
        if left != right:
            changes.append({"operation_key": "", "label": "Карта", "field": DOCUMENT_NORM_FIELD, "old": left, "new": right})
    return changes


# What stays of a crimp line without a number (`without_norm_words`), by the field of the operation it stands in: the terminal, its applicator and strip length are the card.
_LINES_WITHOUT_NORM = {"crimpEnds": ("ends", "art", "name", "applicator", "strip"), "crimpBySection": ("applicator", "strip")}
# «Операция 2 (PRS): нет нормы терминала X» — of what such a warning is; «для …», the reason and the rows it names are its words (`etk_builder._terminal_warnings`).
_MISSING_NORM = re.compile(rf"Операция \d+ \(.*?\): {etk_builder.MISSING_TERMINAL_NORM} .+?(?= для )")


def without_norm_words(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """The document as the automatic revision compares it (coordinator 26.12.2026): a crimp that had no number and still has none is the same crimp, whatever words tell of it — the
    size it is named by, the reason. A line with a number stands whole, so a number that appears, goes or changes is a change; and so is a «нет нормы терминала» warning that was
    not there before or is gone."""
    def lines(rows: Sequence[Any], kept: Sequence[str]) -> list[Any]:
        found: list[Any] = []
        for row in rows:
            if isinstance(row, Mapping) and not str(row.get("crimpHeight") or "").strip() and not str(row.get("pullForce") or "").strip():
                row = {key: row[key] for key in kept if key in row}
                if row in found:
                    continue
            found.append(row)
        return found

    def operation(item: Any) -> Any:
        fields = item.get("fields") if isinstance(item, Mapping) else None
        told = {key: lines(fields[key], kept) for key, kept in _LINES_WITHOUT_NORM.items() if isinstance(fields.get(key), list)} if isinstance(fields, Mapping) else {}
        return {**item, "fields": {**fields, **told}} if told else item
    result = dict(document or {})
    if isinstance(result.get("operations"), list):
        result["operations"] = [operation(item) for item in result["operations"]]
    if isinstance(result.get("warnings"), list):
        told: list[Any] = []
        for warning in result["warnings"]:
            heads = dict.fromkeys(_MISSING_NORM.findall(str(warning)))
            told += [head for head in heads if head not in told] if heads else [warning]
        result["warnings"] = told
    return result


def title_diff(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Operation titles only (the operation title and its card name), same shape as `document_diff`. Not part of
    `document_diff` on purpose: a title alone never re-issues an ETK; a caller that renames on purpose asks for it."""
    before, after = _by_key(old), _by_key(new)
    changes: list[dict[str, str]] = []
    for key, op_new in after.items():
        op_old = before.get(key)
        if op_old is None:
            continue
        name = lambda op: _text((op.get("card") or {}).get("name") if isinstance(op.get("card"), Mapping) else "")  # noqa: E731
        said: list[tuple[str, str]] = []
        for field, read in (("Название операции", lambda op: _text(op.get("title"))), ("Название карты операции", name)):
            left, right = read(op_old), read(op_new)
            # «CUT_WIRE | Резка» → «CUT_WIRE | Отрезка» and «Резка» → «Отрезка» are one change.
            words = (left.split(" | ", 1)[-1], right.split(" | ", 1)[-1])
            if left != right and words not in said:
                said.append(words)
                changes.append({"operation_key": key, "label": _label(op_new), "field": field if len(said) > 1 else "Название операции",
                                "old": left, "new": right})
    return changes


# ── The generator's «Выпустить ревизию N» (RD9 review, coordinator 10.12.2026) ──
# Production, ОТК and passports read the ISSUED document as a whole (`build_config.otkControl`, connections, kit…), so
# for the generator a change is ANY difference of the document once the volatile service marks are removed — not only
# what `document_diff` compares for the automatic revisions (`techcards_all`, `pf_split_existing`, `etk_refresh`, which
# keep their rule). Every difference is named in Russian; one without a name of its own is «Изменены параметры
# сборки: <поле>», never an empty list beside a changed document.

# Accepted warnings of the «Проверка» step: [{key, text, reason, by, at}] — `by`/`at` stamped by the server.
ACCEPTED_KEY = "accepted_warnings"
ACCEPTED_LABEL = "Принято как есть"
# Where an accepted warning came from: «server» — the document's own `warnings` (valid only while the rebuilt document
# still has it), «screen» — a check only the generator screen makes (pinout, wire range…; valid while the client sends it).
ORIGIN_SERVER = "server"
ORIGIN_SCREEN = "screen"
# Service marks at any depth: build fingerprints, the view-only keys, edit stamps (who/when). The machine of a tool
# (`equipment_model_id`) is NOT one: the cutting queue picks the machine by it when there is no inventory number.
_VOLATILE_KEYS = frozenset({"operation_fingerprint", "edited", *VIEW_KEYS})
# Top-level service marks: the provenance (template versions, library commit, reference snapshot), the engine versions
# and the key aliases a rebuild records.
_VOLATILE_TOP = frozenset({"source", "schema_version", "output_version", "operation_key_aliases"})
# The generator form snapshot (`genBuildState.ts`): the engine never reads it, the ETK does not change with it.
FORM_STATE_KEY = "gen_state"
_KIT_LABELS = {"project": "проект", "item": "изделие", "index": "индекс", "name": "наименование",
               "part_quantity": "партия", "mode": "вид сборки"}
_CONFIG_LABELS = {
    "wires": "кабели", "ops": "операции генератора", "endpoints": "разъёмы", "partQty": "партия",
    "assemblyName": "наименование", "assemblyIndex": "индекс", "projectNo": "проект", "itemId": "изделие",
    "coax": "коаксиальная сборка", "topology": "схема жгута", "topologyVersion": "версия схемы жгута",
    "strip": "разделка", "rework": "доработка", "mode": "вид сборки", "tab": "вкладка генератора",
    "manual": "ручная сборка", "wrap": "оплётка и обмотка", "twist": "свивка", "tin": "лужение",
    "route": "схема ПФ", "genRules": "правила генератора", "endLetters": "буквы концов",
}
_TOP_LABELS = {"operations": "операции", "route": "схема ПФ", "coaxVswrNorm": "норма КСВН сборки",
               "otk_control": "контроль ОТК"}
PINOUT_FIELD = "Распиновка и таблица соединений"
OTK_FIELD = "Контроль ОТК"


def normalized_key(value: object) -> str:
    """A warning's key as the screen makes it (`tcGenCheck.checkId`): whitespace collapsed, trimmed."""
    return " ".join(str(value or "").split())


def _plain(value: Any) -> Any:
    """JSON-equal form without the volatile keys (tuples become lists, key order is irrelevant)."""
    def strip(item: Any) -> Any:
        if isinstance(item, Mapping):
            return {str(key): strip(inner) for key, inner in item.items() if key not in _VOLATILE_KEYS}
        if isinstance(item, (list, tuple)):
            return [strip(inner) for inner in item]
        return item
    return json.loads(json.dumps(strip(value), ensure_ascii=False, default=str))


def accepted_warnings(document: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """The document's accepted warnings ({key, text, reason, by, at, origin}); entries without a key are not counted."""
    raw = document.get(ACCEPTED_KEY) if isinstance(document, Mapping) else None
    return [{name: str(item.get(name) or "") for name in ("key", "text", "reason", "by", "at", "origin")}
            for item in raw or [] if isinstance(item, Mapping) and normalized_key(item.get("key"))]


def server_warning_keys(document: Mapping[str, Any] | None) -> set[str]:
    raw = document.get("warnings") if isinstance(document, Mapping) else None
    return {key for item in raw or [] if (key := normalized_key(item))}


def valid_accepted(document: Mapping[str, Any] | None, entries: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """An acceptance is valid only while its warning exists (coordinator, 10.12.2026): of `entries`, those whose key is a
    warning of `document` (origin «server»), plus screen-only ones (a key the document never had as its own warning —
    the generator screen's checks; the caller passes only what the screen still shows). A «server» acceptance whose
    warning the rebuilt document no longer has is dropped: when that warning comes back it is open again."""
    present = server_warning_keys(document)
    kept: list[dict[str, str]] = []
    for item in entries:
        key = normalized_key(item.get("key"))
        if not key:
            continue
        if key in present:
            kept.append({**dict(item), "origin": ORIGIN_SERVER})
        elif item.get("origin") != ORIGIN_SERVER:
            kept.append({**dict(item), "origin": ORIGIN_SCREEN})
    return kept


def with_accepted(document: dict[str, Any], entries: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """`document` carrying the valid ones of `entries` (`valid_accepted`); none — without the key."""
    kept = valid_accepted(document, entries)
    rest = {key: value for key, value in document.items() if key != ACCEPTED_KEY}
    return {**rest, ACCEPTED_KEY: kept} if kept else rest


def comparable_document(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """The document as the generator compares it: no service marks, no form snapshot, accepted warnings as key and
    reason only — who, when and the shown wording are not the decision (accepting again with the same reason is no
    change)."""
    result = _plain(document or {})
    for key in _VOLATILE_TOP:
        result.pop(key, None)
    config = result.get("build_config")
    if isinstance(config, dict):
        config.pop(FORM_STATE_KEY, None)
        config.pop(NORM_UPDATES_KEY, None)  # a refresh's note of reference norms: the norms themselves are compared
        config.pop(ACCEPTED_NORMS_KEY, None)
    accepted = [{"key": normalized_key(item["key"]), "reason": item["reason"]} for item in accepted_warnings(document)]
    result.pop(ACCEPTED_KEY, None)
    if accepted:
        result[ACCEPTED_KEY] = sorted(accepted, key=lambda item: item["key"])
    return result


def _short(value: Any, limit: int = 300) -> str:
    text = value.strip() if isinstance(value, str) else _text(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _line(field: str, old: Any, new: Any, label: str | None = None) -> dict[str, str]:
    return {"operation_key": "", "label": label or field, "field": field, "old": _short(old), "new": _short(new)}


def _otk_text(document: Mapping[str, Any]) -> str:
    return etk_builder.otk_control_text(etk_builder.otk_control(document)) or "каждое изделие"


def _listed(document: Mapping[str, Any], key: str) -> list[str]:
    value = document.get(key)
    return [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False, sort_keys=True)
            for row in (value if isinstance(value, list) else [] if value is None else [value])]


def _accepted_changes(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> list[dict[str, str]]:
    before = {normalized_key(item["key"]): item for item in accepted_warnings(old)}
    after = {normalized_key(item["key"]): item for item in accepted_warnings(new)}
    changes = []
    for key in dict.fromkeys([*after, *before]):
        old, new = before.get(key), after.get(key)
        if old is not None and new is not None and old["reason"] == new["reason"]:
            continue
        text = (new or old or {}).get("text") or key
        changes.append(_line(text, (old or {}).get("reason", ""), (new or {}).get("reason", ""), label=ACCEPTED_LABEL))
    return changes


def _machines(op: Mapping[str, Any]) -> str:
    """The machines of an operation's tooling by `equipment_model_id` («Оборудование» rows), in card order."""
    card = op.get("card")
    tooling = card.get("tooling") if isinstance(card, Mapping) else None
    return ", ".join(
        f"{_text(tool.get('name'))} ({_text(tool.get(etk_builder.EQUIPMENT_ID)) or 'без станка'})"
        for tool in tooling or [] if isinstance(tool, Mapping) and _text(tool.get("section")) == "Оборудование")


def equipment_changes(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """«Станок операции N»: the machine (`equipment_model_id`) of an operation's tooling differs — the cutting queue
    picks the machine by it when the tool has no inventory number."""
    before = _by_key(old)
    changes = []
    for position, op_new in enumerate((new or {}).get("operations") or [], start=1):
        key = _key(op_new) if isinstance(op_new, Mapping) else None
        op_old = before.get(key) if key is not None else None
        if op_old is None:
            continue
        left, right = _machines(op_old), _machines(op_new)
        if left != right:
            changes.append({"operation_key": key, "label": _label(op_new), "field": f"Станок операции {position}",
                            "old": left, "new": right})
    return changes


def issued_document_changes(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None, *,
                            norm_loss: Callable[[Mapping[str, Any]], float | None] | None = None) -> list[dict[str, str]]:
    """What «Выпустить ревизию N» of the generator changes in an issued ETK ([{operation_key, label, field, old, new}]):
    empty exactly when the documents are equal after `comparable_document`."""
    left, right = comparable_document(old), comparable_document(new)
    if left == right:
        return []
    changes = [*document_diff(left, right, norm_loss=norm_loss), *title_diff(left, right), *equipment_changes(left, right)]
    named = {item["field"] for item in changes}
    if _otk_text(left) != _otk_text(right):
        changes.append(_line(OTK_FIELD, _otk_text(left), _otk_text(right)))
    config_old = left.get("build_config") if isinstance(left.get("build_config"), dict) else {}
    config_new = right.get("build_config") if isinstance(right.get("build_config"), dict) else {}
    if left.get("connections") != right.get("connections") or config_old.get("pinout") != config_new.get("pinout"):
        rows_old, rows_new = _listed(left, "connections"), _listed(right, "connections")
        gone = [row for row in rows_old if row not in rows_new] or _listed(config_old, "pinout")
        came = [row for row in rows_new if row not in rows_old] or _listed(config_new, "pinout")
        changes.append(_line(PINOUT_FIELD, gone, came))
    if left.get("topology") != right.get("topology"):
        changes.append(_line("Схема жгута", left.get("topology"), right.get("topology")))
    kit_old = left.get("kit") if isinstance(left.get("kit"), dict) else {}
    kit_new = right.get("kit") if isinstance(right.get("kit"), dict) else {}
    for key in dict.fromkeys([*kit_old, *kit_new]):
        if kit_old.get(key) != kit_new.get(key):
            changes.append(_line(f"Состав и шапка ЭТК: {_KIT_LABELS.get(key, key)}", kit_old.get(key), kit_new.get(key)))
    if config_old.get("kitNotInOperations") != config_new.get("kitNotInOperations"):
        changes.append(_line("Состав вне операций", config_old.get("kitNotInOperations"),
                             config_new.get("kitNotInOperations")))
    changes.extend(_accepted_changes(old, new))
    # Config keys with a line of their own above (the route — when «Схема ПФ» names it).
    config_named = {"otkControl", "pinout", "kitNotInOperations", *(("route",) if "Схема ПФ" in named else ())}
    for key in dict.fromkeys([*config_old, *config_new]):
        if key not in config_named and config_old.get(key) != config_new.get(key):
            changes.append(_line(f"Изменены параметры сборки: {_CONFIG_LABELS.get(key, key)}",
                                 config_old.get(key), config_new.get(key)))
    # Top-level keys: the ones named above are skipped; the rest that differ get the generic line.
    skip = {"warnings", "connections", "topology", "kit", "build_config", ACCEPTED_KEY}
    if any(item["operation_key"] for item in changes):
        skip.add("operations")
    if "Схема ПФ" in named:
        skip.add("route")
    if DOCUMENT_NORM_FIELD in named:
        skip.add("coaxVswrNorm")
    if any(item["field"] == OTK_FIELD for item in changes):
        skip.add("otk_control")
    for key in dict.fromkeys([*left, *right]):
        if key not in skip and left.get(key) != right.get(key):
            changes.append(_line(f"Изменены параметры сборки: {_TOP_LABELS.get(key, key)}", left.get(key), right.get(key)))
    if not changes:  # equal documents returned above: a difference is always named
        changes.append(_line("Изменены параметры сборки: ЭТК", "", "изменена"))
    return changes


def open_warnings(document: Mapping[str, Any] | None) -> list[str]:
    """Server-side warnings of the document (`warnings`) that no accepted warning covers (by `normalized_key`). A warning
    marked «принятием не снимается» (`etk_builder.NOT_ACCEPTABLE`: braids to contacts without a method, G4) stays open
    whatever reason was given."""
    covered = {normalized_key(item["key"]) for item in accepted_warnings(document)}
    raw = document.get("warnings") if isinstance(document, Mapping) else None
    return [text for item in raw or [] if (text := str(item or "").strip())
            and (NOT_ACCEPTABLE in text or normalized_key(text) not in covered)]


def newly_accepted(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> list[dict[str, str]]:
    """Accepted warnings of `new` that `old` did not have with the same reason — what this revision accepted."""
    before = {(normalized_key(item["key"]), item["reason"]) for item in accepted_warnings(old)}
    return [item for item in accepted_warnings(new) if (normalized_key(item["key"]), item["reason"]) not in before]
