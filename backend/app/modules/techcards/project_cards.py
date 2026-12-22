"""Persistent project techcards and electronic-techcard revisions."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

from app.shared.clock import shop_wall

from .etk_wording import as_built, bare_ends, card_end_phrases, card_texts, end_letters, end_letters_of, left_end_letter


class TechcardValidationError(ValueError):
    pass


class TechcardStatus(str, Enum):
    DRAFT = "Черновик"
    ISSUED = "Выдана"


def _positive_number(value: object) -> bool:
    try:
        return float(str(value or "0").replace(",", ".")) > 0
    except ValueError:
        return False


# «Своя операция» ручной сборки (etk_builder): не из библиотеки, кода карты у неё нет — ключ держит её номер в списке.
CUSTOM_OP = "customOp"


# The sheet says «по чертежу», never «по КД» (owner 12.12). The connector text is part of the key of an operation without a
# meaning key (`code::connector::side`): stored hand edits, sketches and revisions are keyed with the old words, so a
# renamed connector keeps the old key spelling.
KD_PRINT_CONNECTOR = "маркировка по чертежу"
KD_PRINT_CONNECTOR_LEGACY = "маркировка по КД"


def operation_key(operation: dict[str, Any]) -> str:
    code = str(operation.get("code") or "").strip()
    connector = str(operation.get("connector") or "").strip().replace(KD_PRINT_CONNECTOR, KD_PRINT_CONNECTOR_LEGACY)
    side = str(operation.get("side") or "").strip()
    if not code and not (operation.get("type") == CUSTOM_OP and connector):
        raise TechcardValidationError("У операции ЭТК отсутствует код")
    if operation.get("operation_key"):
        key = str(operation["operation_key"])
        if not operation.get("opKey") or key != f"{code}::op:{operation['opKey']}::{side}":
            raise TechcardValidationError("Смысловой ключ операции не соответствует её коду и стороне")
        return key
    return f"{code}::{connector}::{side}"


_OPERATION_METADATA = frozenset({
    "id", "index", "position", "order", "created_at", "updated_at", "createdAt", "updatedAt", "timestamp",
    "templateId", "templateVersion", "tPrep", "tOp", "tMachine", "linearTiming",
    # Reference-owned marking times and template tooling/inventory are refreshed separately.
    "markKit", "equipmentTools",
    # with_technology regenerates these caches from the recipe's material fields;
    # old snapshots may lack them. Thermal override safety is checked separately.
    "shrinkMaterials", "shrinkRequirements",
})


def _recipe_identity(operation: Mapping[str, Any]) -> dict[str, Any]:
    """Keep all recipe data except known operation metadata, including future fields.

    Exclusions apply only to the operation itself: nested IDs/indexes identify physical
    wires and endpoints, and nested positions/label text define the work to perform.
    """
    return {key: value for key, value in operation.items() if key not in _OPERATION_METADATA}


# What the references write into a wire of the recipe (`techcard_build.enrich_wire_diameters`: its Ø, the similar marks,
# the base's other Ø): reference data, not the work to do. A legacy positional key whose fingerprint differs only by them
# still names the same operation (review #1452 rehearsal: a wire newly found in the base gave its Ø to 12 issued cards).
_WIRE_REFERENCE_KEYS = frozenset({"outerDiameter", "conductorDiameter", "refSimilar", "refValue"})


def _without_wire_references(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: ([{name: item for name, item in wire.items() if name not in _WIRE_REFERENCE_KEYS}
                       if isinstance(wire, Mapping) else _without_wire_references(wire) for wire in item]
                      if key == "wires" and isinstance(item, list) else _without_wire_references(item))
                for key, item in value.items()}
    if isinstance(value, list):
        return [_without_wire_references(item) for item in value]
    return value


def _fingerprint(op: Mapping[str, Any], raw: Mapping[str, Any]) -> str:
    identity = {"code": op.get("code"), "side": op.get("side") or "",
                "recipe": _recipe_identity(raw), "connector_article": op.get("connector_article") or "",
                # Display consumption totals depend on batch size; per-piece quantities
                # and lengths belong to the recipe. Keep all other material attributes.
                "materials": [{key: value for key, value in item.items() if key != "norm"}
                              for item in op.get("components") or []]}
    encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _reference_free_fingerprints(document: Mapping[str, Any]) -> list[str | None]:
    """Per operation: the fingerprint of its aligned recipe without the references' wire values (None — no aligned
    legacy recipe)."""
    result: list[str | None] = []
    for index, op in enumerate(document.get("operations") or []):
        raw = _aligned_recipe(document, index)
        result.append(None if raw is None or raw.get("opKey") else _fingerprint(op, _without_wire_references(raw)))
    return result


def _aligned_recipe(document: Mapping[str, Any], index: int) -> Mapping[str, Any] | None:
    operations = document.get("operations") or []
    config = document.get("build_config") or {}
    raw_ops = config.get("ops") or []
    if config.get("mode") == "manual" or len(raw_ops) != len(operations):
        return None
    op, raw = operations[index], raw_ops[index]
    if (not isinstance(raw, Mapping) or op.get("position") != index + 1
            or op.get("type") != raw.get("type")
            or str(op.get("side") or "") != str(raw.get("side") or "")
            or (raw.get("templateId") and str(op.get("template_id") or "") != str(raw["templateId"]))):
        return None
    return raw


def json_copy(value: Any) -> Any:
    """A deep copy of JSON data (dicts, lists, scalars) — the same result as `deepcopy` for a stored ETK document,
    about 3.5 times faster (no memo: JSON has no shared references to keep); anything else falls back to `deepcopy`.
    Every card read copies its document (techcards list, 173 cards on prod — TC-PAGE review 10.12)."""
    if isinstance(value, dict):
        return {key: json_copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [json_copy(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, tuple):
        return tuple(json_copy(item) for item in value)
    return deepcopy(value)


def with_operation_fingerprints(document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Backfill identity in a copy of the saved snapshot; issued revision rows remain immutable.

    All keyed attachments (edits, routes and sketches) share this operation identity. Never infer it
    from the new inputs: only the recipe aligned with the saved document can backfill an old card.
    The copy is a full one (`json_copy`): callers change the result in place, the loaded row stays as read.
    """
    if document is None:
        return None
    result = json_copy(dict(document))
    for index, op in enumerate(result.get("operations") or []):
        if op.get("operation_key") or op.get("operation_fingerprint"):
            continue
        raw = _aligned_recipe(result, index)
        if raw is None or raw.get("opKey"):
            continue
        op["operation_fingerprint"] = _fingerprint(op, raw)
    return result


def _positional_operation(op: Mapping[str, Any]) -> bool:
    return str(op.get("connector") or "").split(" · ")[-1].isdigit()


def _operation_layout(op: Mapping[str, Any]) -> dict[str, Any]:
    # Without a recipe even result names can be the only evidence of a piece's length.
    # Ignore instruction/timing updates, but require the rest of the saved layout to match.
    return {key: value for key, value in op.items()
            if key not in {"card", "time", "times", "title", "edited", "operation_fingerprint"}}


def _identity_layout(document: Mapping[str, Any]) -> list[Any]:
    return [_operation_layout(op) for op in document.get("operations") or []]


def _ambiguous_operation(op: Mapping[str, Any]) -> TechcardValidationError:
    name = op.get("title") or op.get("name") or op.get("code") or "без названия"
    materials = ", ".join(str(item.get("art") or item.get("name") or "") for item in op.get("components") or [])
    return TechcardValidationError(
        f"Операция «{name}» ({op.get('position') or op.get('connector')}; {materials}): "
        "позиционный ключ не подтверждает прежнюю операцию — требуется проверка технолога")


def operation_aliases(previous: Mapping[str, Any] | None, document: Mapping[str, Any]) -> dict[str, str]:
    """Map legacy keys using the saved, aligned recipe, never the reordered positions or code alone."""
    previous = with_operation_fingerprints(previous) or {}
    document = with_operation_fingerprints(document) or {}
    old_ops = previous.get("operations") or []
    config = previous.get("build_config") or {}
    raw_ops = config.get("ops") or []
    targets = {operation_key(op) for op in document.get("operations") or []}
    target_ops = {operation_key(op): op for op in document.get("operations") or []}
    target_indexes = {operation_key(op): index for index, op in enumerate(document.get("operations") or [])}
    # Review #1452: the tolerance for the references' wire values keeps the rule «a positional key needs a UNIQUE
    # source and destination» — the cleaned fingerprint must be unique on both cards (two identical cuts stay a conflict).
    clean_old, clean_new = _reference_free_fingerprints(previous), _reference_free_fingerprints(document)
    clean_old_counts, clean_new_counts = Counter(clean_old), Counter(clean_new)

    def same_but_wire_references(old_index: int, new_index: int, fingerprint: str) -> bool:
        old_clean = clean_old[old_index] if old_index < len(clean_old) else None
        new_clean = clean_new[new_index] if new_index < len(clean_new) else None
        return (old_clean is not None and old_clean == new_clean and source_counts[fingerprint] == 1
                and clean_old_counts[old_clean] == 1 and clean_new_counts[new_clean] == 1)
    manual_target = (document.get("build_config") or {}).get("mode") == "manual"
    source_counts = Counter(op.get("operation_fingerprint") for op in old_ops)
    by_fingerprint: dict[str, list[str]] = {}
    for op in document.get("operations") or []:
        if fingerprint := op.get("operation_fingerprint"):
            by_fingerprint.setdefault(fingerprint, []).append(operation_key(op))
    candidates: dict[str, set[str]] = {}
    for index, old in enumerate(old_ops):
        key = operation_key(old)
        raw = raw_ops[index] if len(old_ops) == len(raw_ops) else None
        # A legacy positional key can now name another operation of the same material.
        # When the saved recipe carries semantic identity, it takes precedence even
        # if the old positional key happens to exist in the rebuilt document.
        semantic = (not old.get("operation_key") and config.get("mode") != "manual"
                    and isinstance(raw, Mapping) and raw.get("opKey"))
        if semantic:
            target = None
            if (old.get("position") == index + 1 and old.get("type") == raw.get("type")
                    and str(old.get("side") or "") == str(raw.get("side") or "")
                    and (not raw.get("templateId") or str(old.get("template_id") or "") == str(raw["templateId"]))):
                stable = f"{str(old.get('code') or '').strip()}::op:{raw['opKey']}::{str(old.get('side') or '').strip()}"
                if stable in targets:
                    target = stable
            if target is None and key in targets:
                raise TechcardValidationError("Смысловая операция не сопоставлена: позиционный ключ занят другой операцией")
        elif not old.get("operation_key") and config.get("mode") != "manual":
            fingerprint = old.get("operation_fingerprint")
            target = None
            if fingerprint:
                matches = by_fingerprint.get(fingerprint, [])
                # An occupied positional key cannot disambiguate identical recipes.
                # Require a unique source and destination before transferring any content.
                if matches and (source_counts[fingerprint] > 1 or len(matches) > 1):
                    raise _ambiguous_operation(old)
                if key in targets and manual_target and not matches and not target_ops[key].get("operation_fingerprint"):
                    # The card was switched to «Ручная сборка», which has no recipe identity: a positional
                    # key holds only if it is unique and names exactly the same saved work. A misaligned
                    # generated recipe is not this case — it stays a conflict below.
                    if _positional_operation(old) and (
                            sum((op.get("code"), op.get("side")) == (old.get("code"), old.get("side"))
                                for op in old_ops) > 1
                            or _operation_layout(old) != _operation_layout(target_ops[key])):
                        raise _ambiguous_operation(old)
                    target = key
                elif key in targets:
                    if fingerprint != target_ops[key].get("operation_fingerprint") and not same_but_wire_references(
                            index, target_indexes[key], fingerprint):
                        raise _ambiguous_operation(old)
                    target = key
                else:
                    target = next(iter(matches), None)
            elif _positional_operation(old):
                indistinguishable = sum((op.get("code"), op.get("side")) == (old.get("code"), old.get("side"))
                                        for op in old_ops) > 1
                if indistinguishable or _identity_layout(previous) != _identity_layout(document):
                    raise _ambiguous_operation(old)
                target = key if key in targets else None
            else:
                target = key if key in targets else None
        else:
            target = key if key in targets else None
        if target is not None:
            candidates.setdefault(key, set()).add(target)
    sources: dict[str, set[str]] = {}
    for key, values in candidates.items():
        for target in values:
            sources.setdefault(target, set()).add(key)
    if any(len(values) > 1 for values in candidates.values()) or any(len(keys) > 1 for keys in sources.values()):
        raise TechcardValidationError("Несколько операций имеют одну смысловую идентичность — требуется проверка технолога")
    mapped = {key: next(iter(values)) for key, values in candidates.items()
              if len(values) == 1}
    for alias, old_target in (previous.get("operation_key_aliases") or {}).items():
        target = mapped.get(old_target, old_target if old_target in targets else None)
        if alias in targets and alias != target:
            raise _ambiguous_operation(target_ops[alias])
        if target is not None and (alias not in mapped or mapped[alias] == target):
            mapped[alias] = target
    return {key: target for key, target in mapped.items() if key != target}


def resolved_operation_key(key: str, document: Mapping[str, Any]) -> str | None:
    target = (document.get("operation_key_aliases") or {}).get(key, key)
    return target if target in {operation_key(op) for op in document.get("operations") or []} else None


def with_operation_identity(edited: Mapping[str, Any], base: Mapping[str, Any]) -> dict[str, Any]:
    result = deepcopy(dict(edited))
    for field in ("position", "code", "connector", "side", "operation_key", "opKey", "operation_fingerprint"):
        if field in base:
            result[field] = base[field]
        else:
            result.pop(field, None)
    return result


# What a hand edit may change in a stored operation: the card's texts (the edit window) and the strip sizes of a wire
# cut (the setup technician's correction). The rest of an operation is the generator's.
EDITABLE_CARD = ("safety", "defects", "steps", "tooling")
EDITABLE_STRIP = ("lenA", "lenB")


def with_hand_edit(edited: Mapping[str, Any], base: Mapping[str, Any]) -> dict[str, Any]:
    """The hand-edited operation kept over the newly built one (`base`). In a card with the end letters А/Б (the built
    operation carries `endLetters`) only what a hand edit may change is laid over it — the card's texts, their end phrases
    naming the second end «Б» and the lines the builder writes with the letter alone taken from the new build, the strip
    sizes, the edit mark — so a hand edit made before the card was moved to the new letters never keeps an operation in the
    old ones. Any other card keeps the edited operation as it is, as before."""
    letters = end_letters_of(base)
    if not letters:
        return with_operation_identity(edited, base)
    result = deepcopy(dict(base))
    card = edited.get("card")
    if isinstance(card, Mapping):
        with end_letters(letters):
            built = result["card"] if isinstance(result.get("card"), Mapping) else {"name": card.get("name")}
            result["card"] = as_built(card_end_phrases({**built, **{name: deepcopy(card[name]) for name in EDITABLE_CARD if name in card}}), built)
    strip = (edited.get("fields") or {}).get("strip") if isinstance(edited.get("fields"), Mapping) else None
    if isinstance(strip, Mapping) and isinstance((result.get("fields") or {}).get("strip"), dict):
        result["fields"]["strip"].update({name: strip[name] for name in EDITABLE_STRIP if name in strip})
    if "edited" in edited:
        result["edited"] = deepcopy(edited["edited"])
    return result


def hand_edit_letter_warnings(operations: Sequence[Mapping[str, Any]], kept: Sequence[int]) -> list[str]:
    """What a kept hand edit of a card with the letters А/Б may still call «В» in the technologist's own words: said, never
    guessed: an end named in words, and a line with both ends by the letter alone — one the builder wrote and the technologist
    changed a number in is no longer recognised as its own (`etk_wording.as_built`). `kept` — the places of the hand-edited
    operations."""
    return [f"Операция {operations[index].get('position') or index + 1} ({operations[index].get('code') or 'без кода'}): в тексте ручной "
            "правки осталась буква конца «В»" for index in kept if end_letters_of(operations[index])
            and any(left_end_letter(text) or bare_ends(text) for text in card_texts(operations[index].get("card")))]


def with_override_fingerprints(overrides: Mapping[str, Any] | None,
                               document: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Read-time backfill for edits saved before operation fingerprints existed."""
    if overrides is None:
        return None
    result = deepcopy(dict(overrides))
    edits = result.get("operations")
    if not isinstance(edits, Mapping) or not edits:
        return result
    operations = {}
    for op in (document or {}).get("operations") or []:
        # Read path: a stored row must stay readable even if an old snapshot holds an operation
        # without a code; such an operation has no key, so no saved edit can point at it.
        try:
            operations[operation_key(op)] = op
        except TechcardValidationError:
            continue
    for key, edit in edits.items():
        op = edit.get("operation") if isinstance(edit, Mapping) else None
        fingerprint = operations.get(key, {}).get("operation_fingerprint")
        if isinstance(op, dict) and fingerprint:
            op.setdefault("operation_fingerprint", fingerprint)
    return result


# What a card-level review note starts with (etk_refresh, a rebuild): the ETK card shows it to the technologist and,
# through the production task, to the operator.
REVIEW_NOTE_PREFIX = "нужна проверка технолога: "
DIMENSION_CHANGED = "dimension_changed"
# Config-level sizes of a coax assembly (`build_config.coax` as the builder resolved it). Neither the operation key nor
# its fingerprint carries them, so a hand edit or a sketch saved for one length rode onto another unnoticed (#1020
# review). A change keeps the saved content but flags it: «Длина изменилась — проверьте инструкцию».
ASSEMBLY_DIMENSIONS = {
    "cableLength": "длина кабеля", "finishedLength": "длина изделия L", "lPlusA": "припуск L+ стороны А",
    "lPlusB": "припуск L+ стороны Б", "tutLength": "длина трубки", "tutLengths": "длины трубок",
}
_TUBE_DIMENSIONS = frozenset({"tutLength", "tutLengths"})
_PLACES = {"A": "А", "B": "Б", "middle": "середина"}
_DIMENSION_PHRASE = " изменилась — проверьте "


def _dimension_value(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _dimension_value(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    text = str(value).strip().replace(",", ".")
    try:
        number = Decimal(text)
    except InvalidOperation:
        return text
    return format(number.normalize(), "f") if number.is_finite() else text


def assembly_dimensions(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """The resolved assembly sizes a document was built for ({} — not a coax assembly), numbers normalised so that
    4855, 4855.0 and «4855» are one size."""
    config = (document or {}).get("build_config") if isinstance(document, Mapping) else None
    coax = config.get("coax") if isinstance(config, Mapping) else None
    if not isinstance(coax, Mapping):
        return {}
    return {key: _dimension_value(coax[key]) for key in ASSEMBLY_DIMENSIONS if coax.get(key) not in (None, "", {})}


def _size_text(value: object) -> str:
    if isinstance(value, Mapping):
        return ", ".join(f"{_PLACES.get(key, key)} {item}" for key, item in value.items())
    return str(value).replace(".", ",")


def dimension_change(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """(«Длина изменилась» / «Длина трубки изменилась», «длина кабеля 100 → 200 мм») or None. Only sizes both sides
    know count: a size an older document did not record yet is not a change."""
    before, after = before or {}, after or {}
    changed = [key for key in ASSEMBLY_DIMENSIONS if key in before and key in after and before[key] != after[key]]
    if not changed:
        return None
    head = "Длина трубки изменилась" if all(key in _TUBE_DIMENSIONS for key in changed) else "Длина изменилась"
    return head, ", ".join(f"{ASSEMBLY_DIMENSIONS[key]} {_size_text(before[key])} → {_size_text(after[key])} мм"
                           for key in changed)


def is_dimension_message(text: str) -> bool:
    return _DIMENSION_PHRASE in text and text.startswith("Длина")


def _operation_label(op: Mapping[str, Any]) -> str:
    """«операция 1 «Резка с разделкой»» — the place and the Russian name the ETK shows, never the card code."""
    card = op.get("card") if isinstance(op.get("card"), Mapping) else {}
    last = str(op.get("title") or "").split("|")[-1].strip()
    name = str(card.get("name") or "").strip() or (last if any("а" <= char.lower() <= "я" for char in last) else "")
    place = f"операция {op['position']}" if op.get("position") else "операция"
    return f"{place} «{name}»" if name else place


def _same_moment(stored: object, uploaded: datetime) -> bool:
    """A recorded upload time against the sketch's: by value, not by text. Two aware times compare as instants (UTC);
    when either lost its zone (SQLite), as the wall-clock time both were written in."""
    try:
        recorded = datetime.fromisoformat(str(stored))
    except ValueError:
        return False
    if recorded.tzinfo is not None and uploaded.tzinfo is not None:
        return recorded == uploaded
    return recorded.replace(tzinfo=None) == uploaded.replace(tzinfo=None)


def stale_manual_content(
    previous: Mapping[str, Any] | None, document: Mapping[str, Any], overrides: Mapping[str, Any] | None,
    manual_keys: Sequence[str] = (), sketches: Sequence[OperationSketch] | None = None,
) -> tuple[dict[str, Any] | None, list[dict[str, str]]]:
    """(overrides, conflicts): the hand edits and sketches of `document` whose assembly sizes changed since they were
    saved. The content stays; each gets a `dimension_changed` conflict. A piece without a record was made for (or last
    checked on) `previous`; once its sizes change, the sizes it was made for are recorded in the overrides —
    `operations[key].base_dimensions` (an entry of its own for an edit known only by `manual_operation_keys`),
    `sketch_dimensions[sketch key]` ({dimensions, uploaded_at}) — so the flag stays through later rebuilds until the
    technologist saves the instruction again (a new edit entry has no record) or uploads the sketch again (another
    `uploaded_at`). The record goes when the sizes are back. `sketches` — the card's sketches as they are now (a
    removed one loses its record); None — not known here, the sketch records stay as they are."""
    before, now = assembly_dimensions(previous), assembly_dimensions(document)
    result = deepcopy(dict(overrides or {}))
    by_key = {}
    for op in document.get("operations") or []:
        try:
            by_key[operation_key(op)] = op
        except TechcardValidationError:
            continue
    conflicts: list[dict[str, str]] = []

    def flag(base: Mapping[str, Any], key: str | None, what: str) -> None:
        change = dimension_change(base, now)
        if change is not None and key in by_key:
            conflicts.append({"kind": DIMENSION_CHANGED, "operation_key": key,
                              "message": f"{change[0]} — проверьте {what}: {_operation_label(by_key[key])} ({change[1]})"})

    original = result["operations"] if isinstance(result.get("operations"), dict) else {}
    edits = dict(original)
    for key in dict.fromkeys([*edits, *manual_keys]):
        edit = edits.get(key)
        stored = edit.get("base_dimensions") if isinstance(edit, dict) else None
        base = stored if isinstance(stored, Mapping) else before
        if dimension_change(base, now) is not None:
            # A legacy edit lives only in the document (`manual_operation_keys`): its record needs an entry of its own.
            edits[key] = {**(edit if isinstance(edit, dict) else {}), "base_dimensions": dict(base)}
        elif isinstance(edit, dict):
            rest = {name: value for name, value in edit.items() if name != "base_dimensions"}
            if rest:
                edits[key] = rest
            else:
                edits.pop(key)
        flag(base, resolved_operation_key(key, document), "инструкцию")
    if edits != original:
        if edits:
            result["operations"] = edits
        else:
            result.pop("operations", None)
    if sketches is not None:
        saved = result.get("sketch_dimensions") if isinstance(result.get("sketch_dimensions"), Mapping) else {}
        records: dict[str, Any] = {}
        for sketch in sketches:
            entry = saved.get(sketch.operation_key)
            base = (entry["dimensions"] if isinstance(entry, Mapping) and _same_moment(entry.get("uploaded_at"), sketch.uploaded_at)
                    and isinstance(entry.get("dimensions"), Mapping) else before)
            if dimension_change(base, now) is not None:
                records[sketch.operation_key] = {"dimensions": dict(base), "uploaded_at": sketch.uploaded_at.isoformat()}
            flag(base, resolved_operation_key(sketch.operation_key, document), "эскиз")
        if records:
            result["sketch_dimensions"] = records
        else:
            result.pop("sketch_dimensions", None)
    return (result if result or overrides is not None else None), conflicts


def with_review_messages(note: str | None, messages: Sequence[str]) -> str | None:
    """The card's review note with its size flags replaced by `messages`; every other line of the note stays."""
    note = note or ""
    rest = note[len(REVIEW_NOTE_PREFIX):] if note.startswith(REVIEW_NOTE_PREFIX) else ""
    kept = [part for part in rest.split("; ") if part and not is_dimension_message(part)] if rest else []
    parts = list(dict.fromkeys([*kept, *messages]))
    if parts:
        return REVIEW_NOTE_PREFIX + "; ".join(parts)
    return None if note.startswith(REVIEW_NOTE_PREFIX) else (note or None)


def document_sketches(sketches: Sequence[OperationSketch], current: Mapping[str, Any] | None,
                     target: Mapping[str, Any] | None = None) -> list[OperationSketch]:
    """Present live sketch attachments under the keys of the displayed (possibly pinned) revision."""
    current = current or {}
    target = target if target is not None else current
    aliases = current.get("operation_key_aliases") or {}
    keys = {aliases.get(operation_key(op), operation_key(op)): operation_key(op)
            for op in target.get("operations") or []}
    return [replace(sketch, operation_key=keys[aliases.get(sketch.operation_key, sketch.operation_key)])
            for sketch in sketches if aliases.get(sketch.operation_key, sketch.operation_key) in keys]


def migrated_overrides(overrides: Mapping[str, Any], document: Mapping[str, Any]) -> dict[str, Any]:
    """Persist the one-way key migration after a conflict-free derivation."""
    result = deepcopy(dict(overrides))
    operations = {operation_key(op): op for op in document.get("operations") or []}
    if isinstance(result.get("operations"), dict):
        edits = {}
        for key, edit in result["operations"].items():
            target = resolved_operation_key(key, document)
            if target is None:
                raise TechcardValidationError("Правка операции не сопоставлена с новой ЭТК")
            if target in edits:
                raise TechcardValidationError("Несколько правок сопоставлены с одной операцией ЭТК")
            if isinstance(edit, dict) and isinstance(edit.get("operation"), Mapping):
                edit["operation"] = with_operation_identity(edit["operation"], operations[target])
            edits[target] = edit
        result["operations"] = edits
    route = result.get("route")
    if isinstance(route, dict):
        for block in route.get("blocks") or []:
            mapped = [resolved_operation_key(key, document) for key in block.get("ops") or []]
            if None in mapped:
                raise TechcardValidationError("Операция сохранённой схемы ПФ не сопоставлена с новой ЭТК")
            block["ops"] = mapped
    return result

def _document(value: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TechcardValidationError("ЭТК должна быть JSON-объектом")
    operations = value.get("operations")
    if not isinstance(operations, list) or not operations:
        raise TechcardValidationError("В ЭТК должна быть хотя бы одна операция")
    keys = [operation_key(item) for item in operations if isinstance(item, dict)]
    if len(keys) != len(operations) or len(set(keys)) != len(keys):
        raise TechcardValidationError("Операции ЭТК должны иметь уникальные код и сторону")
    return with_operation_fingerprints(value)


@dataclass(frozen=True)
class ProjectTechcard:
    id: UUID
    version: int
    project: str
    item_index: str
    product_name: str
    source_calculation: str
    deadline: date | None
    status: TechcardStatus
    revision: int
    document: dict[str, Any] | None
    manual_operation_keys: tuple[str, ...]
    created_at: datetime
    updated_at: datetime
    issued_at: datetime | None = None
    # С каким временем ЭТК выдана — стенные часы цеха в день выдачи (0271): печатается и показывается как записано,
    # `issued_at` — только момент (порядок, сравнения).
    issued_local: datetime | None = None
    # Входы и правки для автоматической ревизии: конфиг генератора как пришёл (до норм справочников), правки технолога.
    inputs: dict[str, Any] | None = None
    overrides: dict[str, Any] | None = None
    review_note: str | None = None
    derived_hash: str | None = None

    def __post_init__(self) -> None:
        if self.issued_at is not None and self.issued_local is None:
            object.__setattr__(self, "issued_local", shop_wall(self.issued_at))

    @classmethod
    def create(
        cls, *, project: str, item_index: str, product_name: str,
        source_calculation: str, deadline: date | None, now: datetime,
    ) -> ProjectTechcard:
        values = [str(value or "").strip() for value in (project, item_index, product_name)]
        if not all(values):
            raise TechcardValidationError("Проект, индекс изделия и наименование обязательны")
        return cls(
            id=uuid4(), version=1, project=values[0], item_index=values[1],
            product_name=values[2], source_calculation=str(source_calculation or "").strip(),
            deadline=deadline, status=TechcardStatus.DRAFT, revision=0,
            document=None, manual_operation_keys=(), created_at=now, updated_at=now,
        )

    def rebuild(self, document: dict[str, Any], now: datetime) -> ProjectTechcard:
        rebuilt = _document(document)
        aliases = operation_aliases(self.document, rebuilt)
        if aliases:
            rebuilt["operation_key_aliases"] = aliases
        manual_keys = tuple(resolved_operation_key(key, rebuilt) for key in self.manual_operation_keys)
        if None in manual_keys:
            raise TechcardValidationError("Правка технолога не сопоставлена с операцией — проверьте ЭТК перед пересборкой")
        if self.document and self.manual_operation_keys:
            old_by_key = {resolved_operation_key(operation_key(item), rebuilt): item
                          for item in self.document["operations"]}
            rebuilt["operations"] = [
                with_hand_edit(old_by_key[operation_key(item)], item)
                if operation_key(item) in manual_keys else item
                for item in rebuilt["operations"]
            ]
            left = hand_edit_letter_warnings(rebuilt["operations"], [
                index for index, item in enumerate(rebuilt["operations"]) if operation_key(item) in manual_keys])
            said = rebuilt.get("warnings") or []  # a raw rebuild brings the card's own warnings, this one among them
            if left := [text for text in left if text not in said]:
                rebuilt["warnings"] = [*said, *left]
        revision = self.revision + 1 if self.status is TechcardStatus.ISSUED else self.revision
        return replace(
            self, document=rebuilt, revision=revision, manual_operation_keys=manual_keys,
            overrides=migrated_overrides(self.overrides, rebuilt) if self.overrides else self.overrides,
            version=self.version + 1, updated_at=now,
        )

    def discard_draft(self, now: datetime) -> ProjectTechcard:
        """«Удалить созданные» (SUPPLYMAP deleteGenerated): собранный черновик убирается, выданная ЭТК — нет."""
        if self.status is TechcardStatus.ISSUED:
            raise TechcardValidationError("Выданную ЭТК удалить нельзя — пересоберите её новой ревизией")
        if self.document is None:
            raise TechcardValidationError("Черновик ЭТК ещё не собран")
        return replace(
            self, document=None, manual_operation_keys=(), inputs=None, overrides=None, review_note=None,
            derived_hash=None,
            version=self.version + 1, updated_at=now,
        )

    def issue(self, now: datetime) -> ProjectTechcard:
        if self.document is None:
            raise TechcardValidationError("Сначала соберите электронную техкарту")
        if self.status is TechcardStatus.ISSUED:
            raise TechcardValidationError("Электронная техкарта уже выдана")
        config = self.document.get("build_config") if isinstance(self.document, dict) else None
        operations = config.get("ops") if isinstance(config, dict) else []
        if any(str(item.get("type") or "").startswith("cutWire") for item in operations or []):
            missing = [
                str(item.get("art") or item.get("name") or "—")
                for item in config.get("wires") or []
                if not _positive_number(item.get("length"))
            ]
            if missing:
                raise TechcardValidationError(
                    f"Не указана длина резки: {', '.join(missing)} — укажите длину по КД."
                )
        return replace(
            self, status=TechcardStatus.ISSUED, revision=1,
            issued_at=now, issued_local=shop_wall(now), updated_at=now, version=self.version + 1,
        )

    def edit_operation(
        self, key: str, operation: dict[str, Any], now: datetime, *, live: bool = False,
    ) -> ProjectTechcard:
        """A hand edit of one operation — a new revision. The operation is kept through rebuilds as edited
        (`manual_operation_keys`); `live` — the edit went into the template too, so the operation follows its template
        again (etk_live) and leaves the hand-edited ones."""
        if self.document is None:
            raise TechcardValidationError("Электронная техкарта ещё не собрана")
        if self.status is not TechcardStatus.ISSUED:
            # SUPPLYMAP portalEtkSaveOp: ЭТК-файл появляется только при выдаче, до неё «Электронной ТК нет».
            raise TechcardValidationError("Электронной ТК нет — правка операции возможна после выдачи ЭТК")
        updated_operation = deepcopy(operation)
        if operation_key(updated_operation) != key:
            raise TechcardValidationError("Код и сторона операции при правке не меняются")
        document = with_operation_fingerprints(self.document)
        operations = list(document["operations"])
        indexes = [index for index, item in enumerate(operations) if operation_key(item) == key]
        if not indexes:
            raise TechcardValidationError("Операция ЭТК не найдена")
        operations[indexes[0]] = with_operation_identity(updated_operation, operations[indexes[0]])
        document["operations"] = operations
        return replace(
            self, document=document, revision=self.revision + 1,
            manual_operation_keys=(
                tuple(item for item in self.manual_operation_keys if item != key) if live
                else tuple(dict.fromkeys((*self.manual_operation_keys, key)))
            ),
            version=self.version + 1, updated_at=now,
        )


@dataclass(frozen=True)
class TechcardRevision:
    id: UUID
    project_card_id: UUID
    revision: int
    reason: str
    actor_name: str
    occurred_at: datetime
    document: dict[str, Any]
    # manual — выпустил человек (выдача, правка, пересборка); auto — система после правки справочника/правила.
    source: str = "manual"
    diff: dict[str, Any] | None = None
    # С каким временем ревизия выпущена (0271) — его печатает лист ЭТК; ставит база при записи, None — ещё не записана.
    issued_local: datetime | None = None


@dataclass(frozen=True)
class OperationSketch:
    """The picture attached to one ETK operation (key = `operation_key`); the bytes travel separately."""

    operation_key: str
    file_name: str
    content_type: str
    size: int
    uploaded_by: str
    uploaded_at: datetime
