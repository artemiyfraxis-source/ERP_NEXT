"""Rebuild or patch ISSUED techcards — one journaled command that first shows exactly what changes (ETK content pass, R1).

    python -m app.workflows.techcards_rebuild replay [--from-recipe]              # what the generator makes of a card today
    python -m app.workflows.techcards_rebuild patch press | shrink-card | cable-card | housing-parts | mark-places
    … [--project № …] [--card «№ КБn» …]                                          # which cards; none — every issued one
    … --apply --actor LOGIN --reason «…» --rollback-out FILE                      # write; --card … or one --project, not both
    python -m app.workflows.techcards_rebuild --rollback FILE [--card …] [--apply --actor LOGIN --reason «…»]

An issued techcard is a controlled document: the command refuses and lists, it never guesses. Without `--apply` nothing is
written. Both modes end in `auto_build_project_techcard` (the batch path of `pf_split_existing --regenerate`, which does not
stop at open warnings), so the revision, the journal, the audit event and the ТД kit are the usual ones and no table is
written directly. The revision carries its change list («Что изменилось»), its author is the employee of `--actor` — one who may
revise an issued card on the screen — and its reason, printed in the ТД «Лист регистрации изменений», names the fix and what
changed on the sheet, in words: operation codes stay in the report of the command. The path does not check for itself, so the
command does:

  * the sheet does not change — no revision (a patch the sheet does not show is held);
  * HOLD, listed with the reason: the card waits for the automatic refresh (`etk_refresh` would revise it as it is — a
    revision of this command must carry only its own change); the saved form or recipe did not come back whole (`lost`);
    the operations, a strip, a cut length, a tube piece, a crimp norm (the height, the pull-out force or the applicator of a
    section), a kit row or the ПФ scheme change without being planned; a warning the issued revision did not have (one of the
    form too, where the card records them), or an accepted one that would open again; a hand edit, a sketch or a hand-cut ПФ
    scheme that does not map; an operation whose card or time the technologist chose; one ambiguous operation holds the whole
    card; a ТД set of the project is on signature (a new revision takes the set back to a draft, and no rollback gives the
    signature stage back) — looked at once more under a lock in the transaction that writes the card;
  * a running task of the card is named: it keeps the revision it was launched with.

`replay` — a card with a saved form (`build_config.gen_state`) goes through the form's own code in Node.js
(frontend/src/tcGenRebuild.ts, `npm run build:tcgen`): what «Пересобрать» of the generator would send. `--from-recipe` does the
same for the cards without one — the form is restored from the recipe; a dry run only, it measures what is lost.
`patch` — the saved recipe (`inputs`) gets one named change, everything else stays byte for byte:

  press          PRS_TERMINAL_auto → PRS_TERMINAL_press where the end is already stripped (by the cut or its own operation);
  shrink-card    HEAT_TTK_… ↔ HEAT_TYT_… by the tube the operation shrinks; its minutes from БД.ОП;
  cable-card     CUT_COAX+Nstrip → CUT_CABLE+Nstrip for a cable of more than one core;
  housing-parts  «Надеть детали корпуса» gets its parts (`housingOn`) — only when the kit allows one reading;
  mark-places    «Надеть маркировку» gets its marks with their places, copied from the print operation of the same card.

Rollback: before each card is written its old recipe and its accepted warnings go to `--rollback-out` (JSON lines, a new
file, never overwritten; on the server under /app/data/import — anything else goes with the one-off container). `--rollback`
sends the old recipes back through the same command — only for a card whose recipe is still the one written then. A warning
accepted «как есть» that went with the change comes back with its reason, author and date; one that cannot holds the card. A
line torn by a full disk, a power cut or a cut-off copy is named and skipped, and the card it speaks of is looked up.
Exit code: 0 — done (or a dry run), 1 — a card was not written or a card of the rollback file has nowhere to go back to, 2 —
nothing to work with (no database, card, file or employee with the right, or the generator in Node.js did not answer)."""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cached_property
from decimal import Decimal, InvalidOperation
import hashlib
from itertools import zip_longest
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.modules.identity.application import section_editors
from app.modules.references.application import archived_record_reasons, resolvable_records
from app.modules.references.domain import MATERIAL_TABS, TERMINAL_TABS, archive_key
from app.modules.techcards import etk_derive
from app.modules.techcards.application import (
    REVISE_DENIED,
    AutoBuildProjectTechcardCommand,
    auto_build_project_techcard,
    build_changes,
    preview_project_techcard_changes,
)
from app.modules.techcards.etk_builder import FORM_WARNINGS_KEY, MANUAL_MODE, WORDING_KEY, missing_norms
from app.modules.techcards.etk_derive import ACCEPTED_KEY, ACCEPTED_LABEL, comparable_document, normalized_key, open_warnings
from app.modules.techcards.etk_heat_shrink import material_association
from app.modules.techcards.etk_parts import kit_article
from app.modules.techcards.infrastructure import ProjectTechcardRow
from app.modules.techcards.kitsets import KitAssembly, KitComponent, Kitset, project_key
from app.modules.techcards.project_cards import (
    ProjectTechcard,
    TechcardStatus,
    TechcardValidationError,
    operation_key,
    resolved_operation_key,
)
from app.modules.techcards.td_issues import MAX_TEXT
from app.modules.techcards.td_issues_infrastructure import TdIssueRow
from app.shared.advisory_lock import lock_project_run
from app.shared.clock import shop_now
from app.shared.identity import Actor
from app.workflows.etk_refresh import REASON_BUILDER, Context, evaluate, norm_refresh_enabled
from app.workflows.techcard_build import NORM_FIELDS, Refs, apply_accepted_norms, generator_number, load_refs, with_technology

ACTOR_NAME = "пересборка выданных ЭТК"  # of a dry run: a write is signed by the employee of `--actor`
FORM_KEY = "gen_state"
ROLLBACK_FORMAT = 1
CHANGE, SAME, HOLD = "change", "same", "hold"
ORDER = "порядок операций другой"


class RebuildRefused(RuntimeError):
    """The command cannot start (exit code 2)."""


# ── Numbers and small readers ──

def _rows(value: object) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _number(value: object) -> Decimal | None:
    try:
        number = Decimal(re.sub(r"[ \u00a0\u202f]", "", str(value if value is not None else "")).replace(",", "."))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _show(value: object, places: int = 2) -> str:
    """A number as the shop writes it («4 855», «0,75»); a text that is not a number — as it is, nothing — «»."""
    number = _number(value)
    if number is None:
        return str(value if value is not None else "").strip()
    text = format(round(number, places), "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text or "0").replace(".", ",") or "0"


def _label(card: ProjectTechcard) -> str:
    return f"{card.project} {card.item_index}".strip()


def _digest(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _recipe(card: ProjectTechcard) -> dict[str, Any]:
    """The recipe the issued document was built from, as the generator screen reads it."""
    config = (card.document or {}).get("build_config")
    return config if isinstance(config, dict) else {}


def _form(recipe: Mapping[str, Any]) -> dict[str, Any] | None:
    """The saved form of the generator inside a recipe (`gen_state.S`); None — the card was built before it existed."""
    state = recipe.get(FORM_KEY)
    form = state.get("S") if isinstance(state, dict) else None
    return form if isinstance(form, dict) else None


# ── What a card says: the table before → after ──

_STRIP_PARTS = (("len", ""), ("core", "жилы "), ("braid", "оплётка "))
_SIDES = (("a", "A", "А"), ("b", "B", "В"))


def _strip_text(strip: object) -> str:
    """«А 15 (жилы 3) · В 10»: the ends an operation strips and the lengths, numbers written one way."""
    ends = []
    for flag, side, shown in _SIDES if isinstance(strip, Mapping) else ():
        values = [f"{word}{_show(strip.get(f'{key}{side}'))}" for key, word in _STRIP_PARTS
                  if str(strip.get(f"{key}{side}") or "").strip()]
        if strip.get(flag) or values:
            ends.append(f"{shown} " + (values[0] + (f" ({', '.join(values[1:])})" if values[1:] else "") if values else "без длины"))
    return " · ".join(ends)


def _coax_strips(coax: object) -> str:
    """L1–L3 of both ends of a coax assembly — its strip lengths live in the assembly, not in the operation."""
    ends = []
    for key, shown in (("sideA", "А"), ("sideB", "В")) if isinstance(coax, Mapping) else ():
        end = coax.get(key)
        values = [_show(end.get(name)) for name in ("l1", "l2", "l3")] if isinstance(end, Mapping) else []
        if any(values):
            ends.append(f"{shown} " + "/".join(value or "—" for value in values))
    return " · ".join(ends)


def _pieces(op: Mapping[str, Any], coax: object) -> str:
    """The tube pieces of an operation: a cut names each length («ТУТ 4/2 2×25»), the rest — how many pieces it handles."""
    parts = _rows(op.get("tutParts")) or [{**item, "art": op.get("tutArt")} for item in _rows(op.get("tutSegs"))]
    if parts:
        return ", ".join(f"{str(item.get('art') or '').strip()} {_show(item.get('count'))}×{_show(item.get('len')) or '?'}".strip()
                         for item in parts)
    if op.get("type") == "coaxCutTut" and isinstance(coax, Mapping):
        lengths = coax.get("tutLengths")
        sizes = "/".join(_show(item) for item in (lengths.values() if isinstance(lengths, Mapping) else [coax.get("tutLength")]))
        return f"{_show(op.get('units') or 1)}×{sizes}"
    count = _number(op.get("tutCount"))
    return f"{_show(count)} шт" if count else ""


def _minutes(operation: Mapping[str, Any]) -> Decimal | None:
    """Minutes of the batch; None — the card has no time norm."""
    norms = [_number(row.get("norm")) for row in _rows(operation.get("time"))]
    return None if not norms or None in norms else sum(norms, Decimal(0))


def _setup(operation: Mapping[str, Any]) -> Decimal:
    times = operation.get("times")
    return (_number(times.get("setup_seconds")) or Decimal(0)) / 60 if isinstance(times, Mapping) else Decimal(0)


Crimps = Mapping[str, tuple[str, str, str]]  # «SYM-001T-P0.6, 24 AWG» → crimp height, pull-out force, applicator


def _crimps(operation: Mapping[str, Any]) -> Crimps:
    """The norm of every crimp of an operation as the sheet prints it: by the contact and the section of its wires, or the wire
    when its section is unknown; of one contact and section with other norms — by the end too, then by their order: none of them
    stands in for another. A sheet built before the ends were on it — by its rows per section, else by its one norm."""
    fields = operation.get("fields") if isinstance(operation.get("fields"), Mapping) else {}
    found: dict[str, tuple[str, str, str]] = {}
    whole = [fields] if any(str(fields.get(key) or "").strip() for key in ("crimpHeight", "pullForce")) else []
    rows = _rows(fields.get("crimpEnds")) or _rows(fields.get("crimpBySection")) or whole
    for end in rows:
        name = ", ".join(part for part in (str(end.get("art") or "").strip(),
                                           str(end.get("section") or end.get("wire") or "").strip() or "сечение не определено") if part)
        norm = tuple(str(end.get(key) or "").strip() for key in ("crimpHeight", "pullForce", "applicator"))
        ends = "/".join(map(str, end.get("ends") or []))
        names = [name, *([f"{name} (конец {ends})"] if ends else []), *(f"{name} (обжим {number})" for number in range(3 if ends else 2, len(rows) + 3))]
        found[next(free for free in names if found.get(free, norm) == norm)] = norm
    return found


def _norm_said(norm: tuple[str, str, str] | None) -> str:
    """«высота обжима 0,85 - 0,95, усилие отрыва 19,6, аппликатор S11»; neither a height nor a force — «без нормы»."""
    height, pull, applicator = norm or ("", "", "")
    said = [f"{word} {value}" for word, value in (("высота обжима", height), ("усилие отрыва", pull)) if value] or ["без нормы"]
    return ", ".join([*said, *([f"аппликатор {applicator}"] if applicator else [])])


def _norm_changes(before: Crimps, after: Crimps) -> list[str]:
    """What of an operation's crimp norms differs, crimp by crimp: a number that is lost or another is named with both."""
    lines = []
    for name in dict.fromkeys([*before, *after]):
        was, now = before.get(name), after.get(name)
        if was == now:
            continue
        if was is None or now is None:
            lines.append(f"{name}: " + (f"новый обжим — {_norm_said(now)}" if was is None else f"обжима больше нет — было: {_norm_said(was)}"))
            continue
        lines.append(f"{name}: " + ", ".join(f"{word} {_pair(old, new)}" for word, old, new in zip(
            ("высота обжима", "усилие отрыва", "аппликатор"), was, now) if old != new))
    return lines


@dataclass(frozen=True)
class OpRow:
    key: str
    code: str
    title: str
    strip: str
    pieces: str
    minutes: Decimal | None
    setup: Decimal
    crimps: Crimps = field(default_factory=dict)

    @property
    def time(self) -> str:
        """«15 + 10»: minutes of the batch and of the set-up."""
        return ("не задано" if self.minutes is None else _show(self.minutes)) + (f" + {_show(self.setup)}" if self.setup else "")


@dataclass(frozen=True)
class Sheet:
    """One card as the shop reads it: operations in order, cut lengths, kit per batch, the ПФ scheme, the batch."""
    ops: tuple[OpRow, ...]
    lengths: tuple[tuple[str, str], ...]  # (wire, «360 мм × 1»)
    strips: str
    kit: Mapping[str, Decimal | None]
    scheme: tuple[Any, ...]
    batch: str

    @property
    def time(self) -> str:
        known = [row.minutes for row in self.ops if row.minutes is not None]
        unknown = len(self.ops) - len(known)
        return (f"{_show(sum(known, Decimal(0)))} + подготовка {_show(sum((row.setup for row in self.ops), Decimal(0)))}"
                + (f", без нормы операций: {unknown}" if unknown else ""))


def _op_keys(ops: Sequence[Mapping[str, Any]]) -> list[str]:
    """The generator's key of every operation; one saved without a key — its type, side and place among its twins."""
    seen: Counter = Counter()
    keys = []
    for op in ops:
        key = str(op.get("opKey") or "")
        if not key:
            base = f"{op.get('type') or '?'}{op.get('side') or ''}"
            seen[base] += 1
            key = f"{base}#{seen[base]}"
        keys.append(key)
    return keys


def _scheme(document: Mapping[str, Any]) -> tuple[Any, ...]:
    route = document.get("route") if isinstance(document.get("route"), Mapping) else {}
    blocks = _rows(route.get("blocks"))
    ops = {block.get("key"): tuple(block.get("ops") or ()) for block in blocks}
    edges = _rows(route.get("edges"))
    return (tuple((str(block.get("name") or ""), ops[block.get("key")], bool(block.get("final"))) for block in blocks),
            frozenset((ops.get(edge.get("from")), ops.get(edge.get("to")), _show(edge.get("per_unit"))) for edge in edges))


def _lengths(config: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The wires and the coax cable of a recipe with their cut lengths: («НВ4 0,5 красный», «360 мм × 1»)."""
    found = []
    for wire in _rows(config.get("wires")):
        cores = f", жил {_show(wire.get('cores'))}" if (_number(wire.get("cores")) or 1) > 1 else ""
        found.append((str(wire.get("art") or wire.get("name") or "").strip(),
                      f"{_show(wire.get('length')) or '?'} мм × {_show(wire.get('qty') or 1)}{cores}"))
    if isinstance(coax := config.get("coax"), Mapping):
        found.append((str(coax.get("cableArt") or coax.get("cableName") or "кабель").strip(),
                      f"{_show(coax.get('cableLength')) or '?'} мм × {_show(coax.get('cables') or 1)}"))
    return found


def sheet(document: Mapping[str, Any]) -> Sheet:
    """The table of a stored or built document: its operations with the recipe rows they were built from."""
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    operations, raw = _rows(document.get("operations")), _rows(config.get("ops"))
    raw = raw if len(raw) == len(operations) else [{} for _ in operations]
    coax = config.get("coax")
    keyed = [{**op, "opKey": op.get("opKey") or operation.get("opKey"), "type": op.get("type") or operation.get("type")}
             for op, operation in zip(raw, operations)]
    rows = tuple(
        OpRow(key, str(operation.get("code") or ""), str(operation.get("title") or "").split(" | ")[-1].strip(),
              _strip_text(op.get("strip")), _pieces(op, coax), _minutes(operation), _setup(operation), _crimps(operation))
        for key, op, operation in zip(_op_keys(keyed), raw, operations))
    kit: dict[str, Decimal | None] = {}
    for operation in operations:
        for item in _rows(operation.get("components")):
            unit = str(item.get("unit") or "").strip().rstrip(".").lower()
            name = f"{str(item.get('art') or item.get('name') or '').strip()}, {unit}"
            norm, was = _number(item.get("norm")), kit.get(name, Decimal(0))
            kit[name] = None if norm is None or was is None else was + norm
    return Sheet(rows, tuple(_lengths(config)), _coax_strips(coax), kit, _scheme(document), _show(config.get("partQty")))


@dataclass(frozen=True)
class Difference:
    """What of the table changed, by the names of the report."""
    operations: tuple[str, ...] = ()  # lost, added, another card, another order
    strips: tuple[str, ...] = ()
    lengths: tuple[str, ...] = ()
    pieces: tuple[str, ...] = ()
    norms: tuple[str, ...] = ()  # of the crimps
    minutes: tuple[str, ...] = ()
    kit: tuple[str, ...] = ()
    scheme: bool = False
    batch: str = ""

    @property
    def core(self) -> tuple[str, ...]:
        """The three things a rebuild must not move by itself: operations, strips, cut lengths."""
        parts = ("операции", self.operations), ("зачистки", self.strips), ("длины реза", self.lengths)
        return tuple(name for name, value in parts if value)


def _pair(before: object, after: object) -> str:
    return f"{before or '—'} → {after or '—'}"


def difference(before: Sheet, after: Sheet) -> Difference:
    old, new = {row.key: row for row in before.ops}, {row.key: row for row in after.ops}
    places = {row.key: index for index, row in enumerate(after.ops, start=1)} | {
        row.key: index for index, row in enumerate(before.ops, start=1)}
    both = [key for key in old if key in new]
    operations = [f"операции {places[key]} «{old[key].title}» ({old[key].code}) больше нет" for key in old if key not in new]
    operations += [f"новая операция «{new[key].title}» ({new[key].code})" for key in new if key not in old]
    operations += [f"операция {places[key]}: карта {_pair(old[key].code, new[key].code)}" for key in both
                   if old[key].code != new[key].code]
    if both != [key for key in new if key in old]:
        operations.append(ORDER)

    def rows(name: str) -> list[str]:
        return [f"операция {places[key]}: {_pair(getattr(old[key], name), getattr(new[key], name))}" for key in both
                if getattr(old[key], name) != getattr(new[key], name)]
    kit = [f"{name}: {_pair(_norm(before.kit, name), _norm(after.kit, name))}" for name in dict.fromkeys([*before.kit, *after.kit])
           if _norm(before.kit, name) != _norm(after.kit, name)]
    left, right = Counter(before.lengths), Counter(after.lengths)
    return Difference(
        operations=tuple(operations),
        strips=tuple(rows("strip") + ([_pair(before.strips, after.strips)] if before.strips != after.strips else [])),
        lengths=(*(f"было {name} — {size}" for name, size in (left - right).elements()),
                 *(f"стало {name} — {size}" for name, size in (right - left).elements())),
        pieces=tuple(rows("pieces")),
        norms=tuple(f"операция {places[key]}: {line}" for key in both for line in _norm_changes(old[key].crimps, new[key].crimps)),
        minutes=tuple(rows("time")),
        kit=tuple(kit), scheme=before.scheme != after.scheme,
        batch=_pair(before.batch, after.batch) if before.batch != after.batch else "")


# ── Two recipes, value by value ──

# What the server writes into a recipe from the references on every build (`frontend/src/genEnrichedKeys.json`), the form's own
# snapshot and the stored notes beside the recipe: not something a rebuild can lose.
_NOT_RECIPE = frozenset({
    FORM_KEY, FORM_WARNINGS_KEY, WORDING_KEY, etk_derive.NORM_UPDATES_KEY, etk_derive.ACCEPTED_NORMS_KEY,
    "refOwned", "refSimilar", "refValue", "terminalNorm", "terminalNormB", "markKit", "linearTiming", "equipmentTools",
    "equipment_model_id", "shrinkRequirements", "vswrNorm", "crimpHex", "contactDepth", "d1", "d2", "d3",
})
_MACHINE_WORDS = frozenset({"name", "inventory"})  # of the chosen machine: the reference's words for the same model
RecipeChange = tuple[str, Any, Any]  # (path, before, after): «ops.prsTermB1.wires.1.length», 101, 96


def _empty(value: object) -> bool:
    return value in (None, "", False, 0, [], {})


def _same(before: object, after: object) -> bool:
    if before == after or (_empty(before) and _empty(after)):
        return True
    left, right = (None if isinstance(value, bool) else _number(value) for value in (before, after))
    return left is not None and left == right


def recipe_changes(before: object, after: object, path: str = "") -> list[RecipeChange]:
    """Every value of two generator recipes that differs; operations are matched by their key, other rows by place, numbers by
    value («6.00» = 6). A part that is gone, or new, is one line — not one per value in it."""
    if _same(before, after):
        return []
    step = f"{path}." if path else ""
    if path and (_empty(before) or _empty(after)):
        return [(path, before, after)]
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        skip = _NOT_RECIPE | _MACHINE_WORDS if path.endswith(".machine") else _NOT_RECIPE
        return [line for key in dict.fromkeys([*before, *after]) if key not in skip
                for line in recipe_changes(before.get(key), after.get(key), f"{step}{key}")]
    if isinstance(before, list) and isinstance(after, list):
        if path == "ops":
            left, right = (dict(zip(_op_keys(rows), rows)) for rows in (_rows(before), _rows(after)))
            return [line for key in left if key in right for line in recipe_changes(left[key], right[key], f"{step}{key}")]
        return [line for index, (old, new) in enumerate(zip_longest(before, after), start=1)
                for line in recipe_changes(old, new, f"{step}{index}")]
    return [(path, before, after)]


def _lost(change: RecipeChange) -> bool:
    """The issued recipe held it, the new one does not. The tube of an operation the server finds itself (`material_association`)."""
    return _empty(change[2]) and not change[0].endswith(".shrinkMaterials")


def _value(value: object) -> str:
    """A recipe value for the report: a number, a short text, or how many rows a part has."""
    if isinstance(value, (Mapping, list)):
        text = json.dumps(value, ensure_ascii=False)
        return text if len(text) <= 120 else f"{len(value)} знач."
    text = _show(value) if not isinstance(value, bool) else "да" if value else "нет"
    return text if len(text) <= 160 else text[:159] + "…"


def _grouped(changes: Iterable[RecipeChange]) -> list[str]:
    """«ops.*.wires.*.length: 101 → 96 (мест 12)»: the same change in many rows is one line."""
    found: dict[tuple[str, str, str], list[str]] = {}
    for path, before, after in changes:
        general = re.sub(r"(?<=\.)\d+(?=\.|$)", "*", re.sub(r"^ops\.[^.]+", "ops.*", path))
        found.setdefault((general, _value(before), _value(after)), []).append(path)
    return [f"{paths[0] if len(paths) == 1 else general}: {_pair(before, after)}" + (f" (мест {len(paths)})" if len(paths) > 1 else "")
            for (general, before, after), paths in found.items()]


# ── Patches: one named change of a saved recipe ──

_INNER_WORD = re.compile(r"[^\s()«»]*[A-Za-z_][^\s()«»]*")  # a code, a type of the generator, an id: no name in Russian looks so


@dataclass(frozen=True)
class Library:
    """What a patch may put into a recipe: operation cards by code and the time norms of БД.ОП; archived codes are out."""
    ids: Mapping[str, str]
    codes: Mapping[str, str]
    names: Mapping[str, str]
    norms: Mapping[str, Mapping[str, Any]]
    archived: frozenset[str]

    @staticmethod
    def of(templates: Iterable[Any], refs: Refs) -> Library:
        templates = list(templates)
        return Library(
            ids={archive_key(card.code): card.source_id for card in templates},
            codes={card.source_id: card.code for card in templates},
            names={archive_key(row["code"]): str(row.get("name") or "") for row in refs.operation_norms}
            | {archive_key(card.code): card.name for card in templates},
            norms={archive_key(row["code"]): row for row in refs.operation_norms}, archived=frozenset(refs.archived_operations))

    def code(self, op: Mapping[str, Any]) -> str:
        """The card an operation of a recipe stands on — by its template, else by its БД.ОП code."""
        return self.codes.get(str(op.get("templateId") or ""), "") or str(op.get("opNum") or "").strip()

    def name(self, code: str) -> str:
        return self.names.get(archive_key(code)) or code

    @cached_property
    def _codes(self) -> re.Pattern[str]:
        """The codes inside a warning. SEAL, TWIST and PLASM are words too: they are codes only right after «Операция N» (`in_words`).
        What stands in «…» is a name or a mark somebody typed, never a code."""
        known = {*self.codes.values(), *(str(row["code"]) for row in self.norms.values())}
        listed = "|".join(re.escape(code) for code in sorted(known, key=len, reverse=True) if re.search(r"[_+]", code)) or "(?!)"
        return re.compile(rf"«[^«»]*»|(?P<gap> ?)\((?P<bare>{listed}|[A-Z][^\s()«»]*_[^\s()«»]*)\)|(?<![\w+/.,-])(?P<code>{listed})(?![\w+/-])")

    def in_words(self, text: str) -> str:
        """A warning of the builder for the journal and for paper: «Операция 5 (PRS_TERMINAL_auto): …» → «Операция 5 «Опрессовка
        терминалов»: …». A code without a name, and the type that stands there for an operation without a code, are left out."""
        def head(found: re.Match[str]) -> str:
            inner = found[2]
            if name := self.names.get(archive_key(inner)) if inner else "":
                return f"{found[1]} «{name}»"
            return found[0] if inner and not _INNER_WORD.fullmatch(inner) else found[1]

        def inside(found: re.Match[str]) -> str:
            if not (code := found["bare"] or found["code"]):
                return found[0]  # «…»
            name = self.names.get(archive_key(code))
            return f"{found['gap'] or ''}«{name}»" if name else ""
        text = re.sub(r"(Операция \d+) \(([^()]*)\)", head, text)
        return self._codes.sub(inside, re.sub(rf"нет карточки {_INNER_WORD.pattern}", "нет карточки", text))


@dataclass(frozen=True)
class OpChange:
    """One operation a patch changes: its place in the recipe, the words of the report and what of its row may differ."""
    index: int
    what: str
    said: str = ""  # the words of the revision journal where they differ: card names instead of codes, no word of `TITLES` twice
    code: str = ""  # the card the built operation must have; '' — it stays
    minutes: bool = False
    pieces: bool = False


@dataclass(frozen=True)
class Patched:
    recipe: dict[str, Any]
    changes: tuple[OpChange, ...] = ()
    holds: tuple[str, ...] = ()


@dataclass(frozen=True)
class PatchInput:
    recipe: Mapping[str, Any]  # as saved (`inputs`)
    enriched: Mapping[str, Any]  # the same recipe with today's references: the materials of every operation
    library: Library
    kit: KitAssembly | None


def _place(index: int) -> str:
    return f"операция {index + 1}"


def _ops(recipe: Mapping[str, Any]) -> list[dict[str, Any]]:
    return _rows(recipe.get("ops"))


def _give_card(recipe: dict[str, Any], given: PatchInput, index: int, code: str, *, same_norms: bool, pin: bool = False) -> str | None:
    """Put another operation card on an operation, as the generator does when a card is chosen (`opRow`): the template, the
    БД.ОП code and that row's norms; the saved form remembers the choice. → why it is not done; None — done.
    A time that is not the norm of the present card was typed by hand or is older than БД.ОП: replacing it is a decision."""
    library, op = given.library, _ops(recipe)[index]
    was = library.code(op)
    row, old = library.norms.get(archive_key(code)), library.norms.get(archive_key(was))
    if archive_key(code) not in library.ids:
        return f"карты {code} нет в библиотеке операций — сначала заведите её"
    if row is None:
        return f"строки {code} нет в БД.ОП — сначала заведите её"
    if archive_key(code) in library.archived:
        return f"операция {code} в архиве"
    form, key = _form(recipe) or {}, str(op.get("opKey") or "")
    times = form.get("times")
    own = times.get(key) if isinstance(times, Mapping) else None
    if isinstance(own, Mapping) and str(own.get("tmpl") or "") == str(op.get("templateId") or ""):
        return "время операции введено технологом"
    if key in (form.get("manualTemplates") or ()):
        return f"карту {was} технолог выбрал сам"
    present = _ops(apply_accepted_norms(recipe))[index]
    if old is None or any(_number(present.get(name)) != _number(generator_number(old.get(name))) for name in NORM_FIELDS):
        return f"время операции — не норма {was} из БД.ОП: введено вручную или норма с тех пор изменилась"
    norms = {name: generator_number(row.get(name)) for name in NORM_FIELDS}
    if same_norms and any(_number(present.get(name)) != _number(norms[name]) for name in NORM_FIELDS):
        return f"нормы {was} и {code} в БД.ОП разные — время операции изменилось бы"
    op.update(templateId=library.ids[archive_key(code)], opNum=str(row["code"]), **norms)
    if key and form:
        form["selectedTemplates"] = {**(form.get("selectedTemplates") or {}), key: op["templateId"]}
        if pin:
            # Until the generator's own rule follows the tube, it would put its card back on the next «Пересобрать».
            form["manualTemplates"] = [*(form.get("manualTemplates") or ()), key]
    return None


# What each card of the patches is for: tells two of them apart on paper where the library gives both one name.
_USES = (("PRS_TERMINAL_auto", "автомат, сам зачищает конец"), ("PRS_TERMINAL_press", "пресс, конец уже зачищен"),
         ("HEAT_TTK_", "трубка с клеем"), ("HEAT_TYT_", "трубка без клея"),
         ("CUT_COAX+", "коаксиальный кабель"), ("CUT_CABLE+", "многожильный кабель"))


def _told_apart(was: tuple[str, str], now: tuple[str, str]) -> tuple[str, str]:
    """Two cards, (code, name) each, in words: by name; both of one name, or one without — with what each is for. Never by code:
    this is printed."""
    nameless = [bool(code) and name in ("", code) for code, name in (was, now)]
    if was[1] != now[1] and not any(nameless):
        return was[1], now[1]
    names = ["" if missing else name for missing, (_code, name) in zip(nameless, (was, now))]
    uses = [next((use for start, use in _USES if code.startswith(start)), "") for code, _name in (was, now)]
    return tuple(f"{name} ({use})" if name and use else name or use for name, use in zip(names, uses))


def _card_change(library: Library, index: int, was: str, code: str, **allowed: bool) -> OpChange:
    """Another card on an operation: the report says the codes, the journal the names."""
    old, new = _told_apart((was, library.name(was)), (code, library.name(code)))
    said = f"{_place(index)}: " + (f"вместо «{old}» — " if old else "") + f"«{new}»"
    return OpChange(index, f"{_place(index)}: карта {was} → {code}", said, code, **allowed)


_ENDPOINT = re.compile(r"^(?:prsTerm|insTerm|solderConn)([AB])(\d+)$")
PRS_AUTO, PRS_PRESS = "PRS_TERMINAL_auto", "PRS_TERMINAL_press"


def _stripped_before(ops: Sequence[Mapping[str, Any]], index: int) -> bool | None:
    """Is the end of a hand crimp already stripped when it comes to the press — by its own operation («Зачистка жил», a jacket
    strip that names the cores) or by the cut of its wires? None — its wires come from cuts that say different things.
    A jacketed cable: the cut takes the jacket off, its cores stay whole until their own operation."""
    op, before = ops[index], ops[:index]
    side = str(op.get("side") or "")
    match = _ENDPOINT.match(str(op.get("opKey") or ""))
    for item in before if match else ():
        key = str(item.get("opKey") or "")
        if item.get("type") == "stripCable" and key.endswith(f"{side}{match.group(2)}"):
            if key.startswith("stripCores") or str((item.get("strip") or {}).get(f"core{side}") or "").strip():
                return True

    def name(wire: Mapping[str, Any]) -> tuple[Any, ...]:
        return str(wire.get("art") or ""), str(wire.get("name") or ""), _number(wire.get("length"))
    cuts = [item for item in before if str(item.get("type") or "").startswith("cutWire")]
    said: set[bool] = set()
    for wire in _rows(op.get("wires")):
        if (_number(wire.get("cores")) or 1) > 1:
            said.add(False)
            continue
        said.update(bool((cut.get("strip") or {}).get(side.lower())) for cut in cuts
                    if any(name(own) == name(wire) for own in _rows(cut.get("wires"))))
    return None if len(said) > 1 else said == {True}


def patch_press(given: PatchInput) -> Patched:
    """The strip-and-crimp automat strips the wire itself: an end that arrives stripped goes to the press."""
    recipe = deepcopy(dict(given.recipe))
    changes, holds = [], []
    for index, op in enumerate(_ops(recipe)):
        if op.get("type") != "prsTerm" or given.library.code(op) != PRS_AUTO:
            continue
        stripped = _stripped_before(_ops(recipe), index)
        if stripped is None:
            holds.append(f"{_place(index)}: провода разъёма нарезаны разными операциями — одни зачищены, другие нет")
        elif stripped:
            if why := _give_card(recipe, given, index, PRS_PRESS, same_norms=True):
                holds.append(f"{_place(index)}: {why}")
            else:
                changes.append(_card_change(given.library, index, PRS_AUTO, PRS_PRESS))
    return Patched(recipe, tuple(changes), tuple(holds))


_GLUE = re.compile(r"ттк|клеев", re.IGNORECASE)  # tcGenLogic `isGlueSleeve_`
_SHRINK_CARD = re.compile(r"^HEAT_(TTK|TYT)_(short|long)$")


def patch_shrink_card(given: PatchInput) -> Patched:
    """The shrink card follows the tube: a glue-lined one (ТТК) has its own temperature and time, a plain one (ТУТ) too."""
    recipe = deepcopy(dict(given.recipe))
    enriched = _ops(given.enriched)
    changes, holds = [], []
    for index, op in enumerate(_ops(recipe)):
        was = given.library.code(op)
        card = _SHRINK_CARD.match(was)
        if op.get("type") != "heatTut" or card is None:
            continue
        tubes = material_association(enriched[index], given.enriched)
        kinds = {"TTK" if _GLUE.search(f"{tube.get('name') or ''} {tube.get('article') or ''}") else "TYT" for tube in tubes}
        if len(kinds) > 1:
            names = ", ".join(tube.get("name") or tube.get("article") or "" for tube in tubes)
            holds.append(f"{_place(index)}: в одной усадке и клеевые, и обычные трубки — {names}")
        if len(kinds) != 1 or kinds == {card.group(1)}:
            continue  # a tube nobody named says nothing about the card: such an operation is not touched
        code = f"HEAT_{kinds.pop()}_{card.group(2)}"
        if why := _give_card(recipe, given, index, code, same_norms=False, pin=True):
            holds.append(f"{_place(index)}: {why}")
        else:
            changes.append(_card_change(given.library, index, was, code, minutes=True))
    return Patched(recipe, tuple(changes), tuple(holds))


_COAX_CUT = re.compile(r"^CUT_COAX\+([12]strip)$")


def patch_cable_card(given: PatchInput) -> Patched:
    """A multicore cable is cut and stripped by its own card (`tcGenLogic`: CUT_CABLE+Nstrip), not by the coax one."""
    recipe = deepcopy(dict(given.recipe))
    changes, holds = [], []
    for index, op in enumerate(_ops(recipe)):
        was = given.library.code(op)
        card = _COAX_CUT.match(was)
        if op.get("type") != "cutWireStrip" or card is None:
            continue
        cores = [_number(wire.get("cores")) or 1 for wire in _rows(op.get("wires"))]
        if not cores or min(cores) <= 1:
            holds.append(f"{_place(index)}: у кабеля не записано больше одной жилы — коаксиал это или многожильный, решает технолог")
            continue
        code = f"CUT_CABLE+{card.group(1)}"
        if why := _give_card(recipe, given, index, code, same_norms=True):
            holds.append(f"{_place(index)}: {why}")
        else:
            op["cardWant"] = code  # as the generator writes it
            changes.append(_card_change(given.library, index, was, code))
    return Patched(recipe, tuple(changes), tuple(holds))


_HOUSING_ON = re.compile(r"^onHousing([AB]\d+)$")
_HOUSING_ROW = re.compile(r"корпус|кожух|патрубок|housing|hood", re.IGNORECASE)  # tcGenHousing `housingRows_`


def _connectors(ops: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """End («A1») → the connector the recipe mounts there."""
    found: dict[str, Mapping[str, Any]] = {}
    for op in ops:
        match = _ENDPOINT.match(str(op.get("opKey") or ""))
        end = op.get("ep")
        if match and isinstance(end, Mapping) and str(end.get("connArt") or "").strip():
            found.setdefault(match.group(1) + match.group(2), end)
    return found


def _kit_rows(kit: KitAssembly | None) -> dict[str, KitComponent]:
    """The kit as the generator reads it (`project_kitset.generator_bom`): by the article that is used, without the rows set to 0."""
    rows = {}
    for part in kit.components if kit is not None else ():
        article = part.article if part.manual else kit_article(part.article, part.name)["art"]
        if part.per_unit:
            rows[str(article or part.name).strip()] = part
    return rows


def patch_housing_parts(given: PatchInput) -> Patched:
    """«Надеть детали корпуса» stands on the tube card, which speaks of tubes only; with `housingOn` the builder writes the parts,
    their end and their check. The kit is read one way only: no separate housing part in it — the parts came with the
    connector of that end."""
    recipe = deepcopy(dict(given.recipe))
    ops, kit = _ops(recipe), _kit_rows(given.kit)
    connectors = _connectors(ops)
    known = {name.casefold() for name in kit}
    used = {str(end.get("connArt") or "").strip().casefold() for end in connectors.values()}
    parts = [name for name, part in kit.items() if _HOUSING_ROW.search(f"{part.type} {part.name}")
             and not part.type.strip().casefold().startswith("соед") and name.casefold() not in used]
    changes, holds = [], []
    for index, op in enumerate(ops):
        match = _HOUSING_ON.match(str(op.get("opKey") or ""))
        if op.get("type") != "insTut" or match is None or op.get("housingOn"):
            continue
        article = str((connectors.get(match.group(1)) or {}).get("connArt") or "").strip()
        why = ("состав КБ не найден" if given.kit is None
               else "разъём этого конца в рецепте не назван" if not article
               else f"разъёма {article} нет в составе КБ" if article.casefold() not in known
               else f"в составе есть отдельные детали корпуса ({', '.join(parts)}) — какая к этому разъёму, решает технолог"
               if parts else "")
        if why:
            holds.append(f"{_place(index)}: {why}")
            continue
        end = str(op.get("branch") or "").strip() or re.sub(r"^.*детали корпуса\s*", "", str(op.get("label") or "")).strip()
        end = end or match.group(1)
        # No tube in this operation: with a count the builder would keep the tube steps beside the parts.
        op.update(housingOn=[{"art": f"корпус разъёма {article}", "end": end, "side": match.group(1)[0]}], tutCount=0)
        part = f"корпус разъёма {article}, конец {end}"
        changes.append(OpChange(index, f"{_place(index)}: детали корпуса — {part}", f"{_place(index)}: {part}", pieces=True))
    return Patched(recipe, tuple(changes), tuple(holds))


_MARK_ON = re.compile(r"^onMark(?:([AB])(\d+))?$")


def _aims_at(target: object, name: str) -> bool:
    """«Что маркируем» of a mark names the connector: «Разъём X1», «Ветвь X1 (DB-9F)» (tcGenMarks `markTargetIs`)."""
    text = str(target or "").strip()
    return bool(name) and any(text == f"{kind} {name}" or text.startswith(f"{kind} {name} (") for kind in ("Разъём", "Ветвь"))


def patch_mark_places(given: PatchInput) -> Patched:
    """«Надеть маркировку» without its marks says neither which mark nor where. The print operation of the same card has them:
    the ones aimed at this operation's connector — and they must be the marks the operation names, all of them."""
    recipe = deepcopy(dict(given.recipe))
    ops = _ops(recipe)
    of_marks = [op for op in ops if op.get("markTube") and not op.get("wireMarks")]
    printed = [mark for op in of_marks if op.get("type") == "cutTut" for mark in _rows(op.get("marks"))]
    put_on = [op for op in of_marks if op.get("type") == "insTut"]
    names: dict[str, set[str]] = {}
    for op in ops:
        match, end = _ENDPOINT.match(str(op.get("opKey") or "")), op.get("ep")
        if match and isinstance(end, Mapping) and str(end.get("label") or "").strip():
            names.setdefault(match.group(1) + match.group(2), set()).add(str(end["label"]).strip())
    changes, holds = [], []
    for index, op in enumerate(ops):
        match = _MARK_ON.match(str(op.get("opKey") or ""))
        if op not in put_on or match is None or op.get("marks"):
            continue
        end = f"{match.group(1)}{match.group(2)}" if match.group(1) else ""
        label = names.get(end) or set()
        if end:
            marks = [mark for mark in printed if any(_aims_at(mark.get("target"), name) for name in label)]
        else:
            marks = printed if len(put_on) == 1 else []
        said = str(op.get("label") or "").partition(" — ")[2]
        unsaid = [mark for mark in marks if said and f"«{str(mark.get('text') or mark.get('target') or '').strip()}»" not in said]
        count = sum((_number(mark.get("qty")) or Decimal(1) for mark in marks), Decimal(0))
        why = ("в карте нет операции печати с метками" if not printed
               else f"обозначение разъёма {end} в рецепте не одно" if len(label) > 1
               else "ни одна напечатанная метка не названа для этого разъёма" if not marks
               else f"напечатано меток {_show(count)}, надевается {_show(op.get('tutCount'))}" if count != _number(op.get("tutCount"))
               else "надписи меток не те, что названы в операции" if unsaid
               else "у метки не задано место" if any(not str(mark.get("place") or "").strip() for mark in marks) else "")
        if why:
            holds.append(f"{_place(index)}: {why}")
            continue
        op["marks"] = deepcopy(marks)
        shown = "; ".join(f"«{mark.get('text') or mark.get('target')}» — {mark.get('place')}" for mark in marks)
        changes.append(OpChange(index, f"{_place(index)}: места меток — {shown}", f"{_place(index)}: {shown}"))
    return Patched(recipe, tuple(changes), tuple(holds))


PATCHES: Mapping[str, Callable[[PatchInput], Patched]] = {
    "press": patch_press, "shrink-card": patch_shrink_card, "cable-card": patch_cable_card,
    "housing-parts": patch_housing_parts, "mark-places": patch_mark_places,
}
TITLES = {  # the same fixes by the words of the revision journal and the ТД notice
    "press": "обжим зачищенного конца на прессе", "shrink-card": "карта усадки по трубке",
    "cable-card": "карта резки многожильного кабеля", "housing-parts": "названы детали корпуса",
    "mark-places": "названы места меток",
}


# ── One card: plan ──

@dataclass(frozen=True)
class Plan:
    card: ProjectTechcard
    verdict: str
    holds: tuple[str, ...] = ()
    changes: tuple[str, ...] = ()  # the planned changes, for the report
    places: frozenset[int] = frozenset()  # and the operations they touch
    said: str = ""  # the same for the revision journal
    recipe: dict[str, Any] | None = None  # what the card's `inputs` become
    built: ProjectTechcard | None = None
    before: Sheet | None = None
    after: Sheet | None = None
    values: tuple[str, ...] = ()  # what differs in the recipe itself, by path (a replay: a patch names its changes)
    other: tuple[str, ...] = ()  # what else of the document differs, by operation
    listed: tuple[Mapping[str, str], ...] = ()  # the change list of the revision: «Что изменилось» of the journal
    restored: tuple[Mapping[str, Any], ...] = ()  # a rollback: the acceptances that come back as they were saved
    notes: tuple[str, ...] = ()  # said beside the verdict, never a reason for it
    tasks: tuple[str, ...] = ()

    @property
    def diff(self) -> Difference:
        return difference(self.before, self.after) if self.before is not None and self.after is not None else Difference()


@dataclass(frozen=True)
class Shop:
    """The database the command works on, read once: references, the operation library, the kits, the running tasks."""
    techcards: Callable[[], Any]
    references: Callable[[], Any] | None
    actor: Actor
    now: datetime
    running: tuple[Any, ...]
    refs: Refs
    library: Library
    kitsets: Mapping[str, Kitset]
    context: Context

    @staticmethod
    def open(techcards: Callable[[], Any], references: Callable[[], Any] | None, actor: Actor, now: datetime,
             running: Sequence[Any] = ()) -> Shop:
        norms = norm_refresh_enabled()
        refs = load_refs(references, norms=norms) if references is not None else Refs(None)
        with techcards() as uow:
            metadata, templates = uow.operation_cards.metadata(), tuple(uow.operation_cards.list())
            kitsets = {project_key(kitset.project): kitset for kitset in uow.kitsets.list()}
        if not templates:
            raise RebuildRefused("Библиотека операционных карт не загружена — пересобрать нечем")
        context = Context(
            refs=refs, templates=templates, commit=str((metadata or {}).get("source_commit") or ""),
            snapshot=dict(refs.snapshot) if refs.snapshot is not None else None, builder=etk_derive.builder_hash(),
            reason=REASON_BUILDER, now=now, norms=norms)
        return Shop(techcards, references, actor, now, tuple(running), refs, Library.of(templates, refs), kitsets, context)

    def assembly(self, card: ProjectTechcard) -> tuple[Kitset | None, KitAssembly | None]:
        kitset = self.kitsets.get(project_key(card.project))
        return kitset, kitset.assembly(card.item_index) if kitset is not None else None

    def tasks(self, card: ProjectTechcard) -> tuple[str, ...]:
        """The running tasks of the card: each keeps the revision it was launched with (a task before 0089 has no card id)."""
        own = [task for task in self.running if task.techcard_id == card.id or (
            task.techcard_id is None and project_key(task.project) == project_key(card.project) and task.item == card.item_index)]
        return tuple(str(task.number) + (f" (ревизия {task.techcard_revision})" if task.techcard_revision else "") for task in own)

    def signing(self, card: ProjectTechcard) -> str:
        """The КБ of the card's project whose ТД set is on signature; '' — none. Read every time: it changes under our hands."""
        with self.techcards() as uow:
            return _signing(uow.session, card.project)

    def command(self, card: ProjectTechcard, recipe: Mapping[str, Any],
                restored: Sequence[Mapping[str, Any]] = ()) -> AutoBuildProjectTechcardCommand:
        config, source = with_technology(recipe, refs=self.refs)
        return AutoBuildProjectTechcardCommand(
            card_id=card.id, expected_version=card.version, actor=self.actor, now=self.now, config=config, inputs=dict(recipe),
            technology_source=source, restored_warnings=tuple(restored) or None)

    def build(self, card: ProjectTechcard, recipe: Mapping[str, Any], restored: Sequence[Mapping[str, Any]] = ()) -> ProjectTechcard:
        """The card this recipe would give, hand edits and sketches mapped; nothing is written. Raises — it does not build."""
        return preview_project_techcard_changes(self.command(card, recipe, restored), self.techcards())[0]

    def waiting(self, card: ProjectTechcard) -> str:
        """What the automatic refresh would do with the card as it is; '' — nothing, the card is up to date."""
        with self.techcards() as uow:
            sketches = tuple(uow.techcards.sketches(card.id))
        _updated, _revision, result = evaluate(card, self.context, saved_sketches=sketches)
        if result.conflicts:
            return "карта ждёт технолога: " + "; ".join(dict.fromkeys(item["message"] for item in result.conflicts))
        if result.status == "unchanged":
            return ""
        names = ", ".join(dict.fromkeys(item["field"] for item in result.changes))
        return f"карта ещё не обновлена по справочникам и правилам сборки ({names}) — сначала etk_refresh"


def _signing(session: Session, project: str, *, lock: bool = False) -> str:
    """`Shop.signing` in an open transaction. `lock` — the open ТД sets of the project stay as they are read until it ends: one that is
    being sent for signature is waited for and then seen, one sent later waits and finds its set changed."""
    items = {card: item for card, name, item in session.execute(
        select(ProjectTechcardRow.id, ProjectTechcardRow.project, ProjectTechcardRow.item_index)) if project_key(name) == project_key(project)}
    # by status alone («signing») a set that is still a draft for everybody else would be neither locked nor waited for
    sets = select(TdIssueRow.project_card_id, TdIssueRow.status).where(
        TdIssueRow.project_card_id.in_(list(items)), TdIssueRow.status.in_(("draft", "signing"))).order_by(TdIssueRow.id)
    return ", ".join(sorted({items[card] for card, status in session.execute(sets.with_for_update() if lock else sets) if status == "signing"}))


REFUSALS = (TechcardValidationError, ValueError, KeyError, TypeError)  # what a build raises on a recipe it cannot take


def _new_warnings(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Warnings the issued revision did not have, and accepted ones that would open again. A warning names its operation as
    «Операция N (КОД)»: when only the operation's card changed, it is the same warning. So is a missing norm of a terminal in
    other words (its reason is told since 23.12.2026, `missing_norms`) — only while the operation's crimps without a number are
    the same and none lost its number (coordinator 23.12.2026). Accepted in the old words, it opens again."""
    old_codes = [str(op.get("code") or "") for op in _rows(before.get("operations"))]
    new_codes = [str(op.get("code") or "") for op in _rows(after.get("operations"))]

    def as_before(text: str) -> str:
        match = re.match(r"^Операция (\d+) \((.*?)\):", text)
        index = int(match.group(1)) - 1 if match else -1
        if match is None or not 0 <= index < min(len(old_codes), len(new_codes)) or match.group(2) != new_codes[index]:
            return text
        return f"Операция {index + 1} ({old_codes[index]}):{text[match.end():]}"
    had = {normalized_key(item) for item in before.get("warnings") or ()}
    accepted = had - {normalized_key(item) for item in open_warnings(before)}

    crimps = [[_crimps(op) for op in _rows(document.get("operations"))] for document in (before, after)]

    def no_other_missing(text: str) -> bool:
        index = int(re.match(r"\D+(\d+)", text)[1]) - 1  # «Операция 5 (…): нет нормы …» (`missing_norms`)
        was, now = (rows[index] if index < len(rows) else {} for rows in crimps)
        bare = [{name for name, (height, pull, _applicator) in norms.items() if not (height or pull)} for norms in (was, now)]
        return bare[0] == bare[1] and was.keys() - bare[0] <= now.keys() - bare[1]

    def among(text: str, known: set[str]) -> bool:
        norms = missing_norms([as_before(text)])
        return normalized_key(as_before(text)) in known or bool(norms) and norms <= missing_norms(known) and no_other_missing(text)
    return [*(f"новое предупреждение: {str(item).strip()}" for item in after.get("warnings") or () if not among(str(item), had)),
            *(f"принятое предупреждение снова открыто: {item}" for item in open_warnings(after) if among(item, accepted))]


def _unplanned(before: Sheet, after: Sheet, planned: Sequence[OpChange]) -> list[str]:
    """What a patch changed beyond its own operations — nothing may."""
    diff = difference(before, after)
    allowed = {f"{_place(change.index)}: карта {_pair(before.ops[change.index].code, change.code)}"
               for change in planned if change.code}

    def loose(lines: Sequence[str], may: Callable[[OpChange], bool]) -> list[str]:
        own = tuple(f"{_place(change.index)}:" for change in planned if may(change))
        return [line for line in lines if not (own and line.startswith(own))]
    found = [line for line in diff.operations if line not in allowed]
    found += [f"зачистка — {line}" for line in diff.strips] + [f"длина реза — {line}" for line in diff.lengths]
    found += [f"отрезки — {line}" for line in loose(diff.pieces, lambda change: change.pieces)]
    found += [f"норма обжима — {line}" for line in diff.norms]
    found += [f"минуты — {line}" for line in loose(diff.minutes, lambda change: change.minutes)]
    found += [f"комплект — {line}" for line in diff.kit]
    found += (["схема ПФ"] if diff.scheme else []) + ([f"партия {diff.batch}"] if diff.batch else [])
    missed = [f"{_place(change.index)}: карта {change.code} не встала" for change in planned
              if change.code and after.ops[change.index].code != change.code]
    return [f"лишнее изменение: {line}" for line in found] + missed


_TITLE, _WARNINGS = "Название операции", "Предупреждения сборки"  # the fields of `etk_derive.title_diff` and `document_diff`
_OF_RECIPE = "Изменены параметры сборки: "
_RECIPE_LINE = f"{_OF_RECIPE}операции генератора"  # said by the table itself
_SAID = {f"{_OF_RECIPE}схема ПФ": "минуты в схеме ПФ"}  # the scheme itself is compared by the table


def _changes(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None, library: Library | None = None) -> tuple[dict[str, str], ...]:
    """What of the document differs, in the shape of the journal's «Что изменилось», by the operation keys of the new one. An
    operation whose card changed has another key: it is compared as the same operation, else the list would only say «убрана /
    новая». The recipe's own line is left out: the operations say it. `library` — for the journal: names instead of codes."""
    old, new = dict(old or {}), dict(new or {})
    was, now = _rows(old.get("operations")), _rows(new.get("operations"))
    if len(was) == len(now):
        old["operations"] = [{**before, **{name: op[name] for name in ("code", "operation_key") if name in op}}
                             if op.get("opKey") and op.get("opKey") == before.get("opKey") else before for before, op in zip(was, now)]
    lines = [item for item in build_changes(old, new) if item["field"] != _RECIPE_LINE]
    if library is None:
        return tuple(lines)
    worded = [(item, _worded(item, library)) for item in lines]
    # A line whose only difference was a code says nothing in words; a long value is cut in the list and may look the same as it is.
    return tuple(said for item, said in worded if said["old"] != said["new"] or item["old"] == item["new"])


def _worded(item: Mapping[str, str], library: Library) -> dict[str, str]:
    """A line of the list without operation codes. The builder puts them into its warnings and before a title («КОД | Название»);
    the rest is what the sheet shows, marks and all, or what people wrote: the reason of an acceptance stays as it is."""
    said = dict(item)
    if item["label"] == ACCEPTED_LABEL:
        said["field"] = library.in_words(item["field"])
    elif item["field"] == _WARNINGS:
        said.update(old=library.in_words(item["old"]), new=library.in_words(item["new"]))
    elif item["field"] == _TITLE:
        titles = (item[side].partition(" | ") for side in ("old", "new"))
        said["old"], said["new"] = _told_apart(*((code, name) if bar else ("", code) for code, bar, name in titles))
    return said


def _field_name(item: Mapping[str, str]) -> str:
    return re.sub(r"^(Станок) операции \d+$", r"\1", _SAID.get(item["field"], item["field"]))


def _other(old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> tuple[str, ...]:
    """What of the document differs, one line per operation: «Операция 3 «…»: Ход операции, Инструмент»."""
    fields: dict[str, list[str]] = {}
    for item in _changes(old, new):
        fields.setdefault(item["label"] if item["operation_key"] else "", []).append(_field_name(item))
    return tuple((f"{label}: " if label else "") + ", ".join(dict.fromkeys(names)) for label, names in fields.items())


def _first(lines: Sequence[str], most: int = 4) -> str:
    """A journal line and a printed ТД notice are read, not scrolled: the first lines and how many are left."""
    return "; ".join(lines[:most]) + (f" и ещё {len(lines) - most}" if len(lines) > most else "")


def _on_sheet(changes: Iterable[Mapping[str, str]], document: Mapping[str, Any]) -> str:
    """«операция 5 — ход операции, инструмент; предупреждения сборки»: what of the sheet a revision changes. An acceptance is
    said on its own, a parameter of the recipe is not on the sheet."""
    places = {key: _place(index) for index, key in enumerate(map(_key, _rows(document.get("operations")))) if key}
    fields: dict[str, list[str]] = {}
    for item in changes:
        name = _field_name(item)
        if item["label"] != ACCEPTED_LABEL and not name.startswith(_OF_RECIPE):
            fields.setdefault(places.get(item["operation_key"], ""), []).append(name[:1].lower() + name[1:] if name[1:2].islower() else name)
    return _first([(f"{place} — " if place else "") + ", ".join(dict.fromkeys(names)) for place, names in fields.items()])


def _key(op: Mapping[str, Any]) -> str:
    """The key an operation is found by; '' — an old one without a key."""
    try:
        return operation_key(op)
    except TechcardValidationError:
        return ""


def _accepted(document: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The warnings accepted «как есть», as the document stores them: key, text, reason, who, when, where from."""
    return _rows((document or {}).get(ACCEPTED_KEY))


def _acceptance(item: Mapping[str, Any], library: Library | None = None) -> str:
    """«Нет нормы обжима» — причина «норма будет», Анна, 19.10.2026. `library` — for the journal: the warning without its code."""
    text = str(item.get("text") or item.get("key"))
    at = str(item.get("at") or "")
    day = re.sub(r"^(\d{4})-(\d\d)-(\d\d).*$", r"\3.\2.\1", at)
    who = ", ".join(part for part in (str(item.get("by") or ""), day) if part)
    return f"«{library.in_words(text) if library else text}» — причина «{item.get('reason')}»" + (f", {who}" if who else "")


def _gone_acceptances(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> list[str]:
    """An acceptance lives only as long as its warning: what goes with a change is said, and the rollback file has it."""
    left = {normalized_key(item.get("key")) for item in _accepted(after)}
    return [f"вместе с предупреждением уйдёт и его принятие (откат его вернёт): {_acceptance(item)}"
            for item in _accepted(before) if normalized_key(item.get("key")) not in left]


def _edited(card: ProjectTechcard) -> set[int]:
    """Places of the operations the technologist rewrote by hand: a rebuild keeps their sheets as they are."""
    document = card.document or {}
    saved = (card.overrides or {}).get("operations") or {}
    keys = {resolved_operation_key(str(key), document) for key in [*card.manual_operation_keys, *saved]}
    return {index for index, key in enumerate(map(_key, _rows(document.get("operations")))) if key and key in keys}


def _notes(card: ProjectTechcard) -> list[str]:
    edited = sorted(_edited(card))
    return [f"правлено вручную: {', '.join(_place(index) for index in edited)} — листы остаются как есть"] if edited else []


def _ground(shop: Shop, card: ProjectTechcard) -> tuple[str, ProjectTechcard | None]:
    """(why the card cannot be touched at all, the card its own recipe gives today): what the references and rules alone would
    change is not the command's doing and must not travel with it."""
    if not isinstance(card.inputs, dict) or not card.inputs:
        return "у карты нет сохранённого рецепта — сначала etk_inputs_backfill", None
    if waiting := shop.waiting(card):
        return waiting, None
    try:
        return "", shop.build(card, card.inputs)
    except REFUSALS as error:
        return f"не собирается из своего рецепта: {error}", None


def _shown(document: Mapping[str, Any] | None) -> dict[str, Any]:
    """The document as the shop reads it: without the service marks and the recipe behind it. A revision that changes only the
    recipe would be a new number on the same sheet."""
    return {name: value for name, value in comparable_document(document).items() if name != "build_config"}


def plan_patch(shop: Shop, card: ProjectTechcard, name: str) -> Plan | None:
    """What the patch makes of one issued card; None — nothing in it is the patch's business."""
    recipe = card.inputs if isinstance(card.inputs, dict) and card.inputs else _recipe(card)
    if recipe.get("mode") == MANUAL_MODE:
        return None
    patched = PATCHES[name](PatchInput(recipe, with_technology(recipe, refs=shop.refs)[0], shop.library, shop.assembly(card)[1]))
    if not patched.changes and not patched.holds:
        return None
    before, edited = sheet(card.document or {}), _edited(card)
    plan = Plan(card, HOLD, changes=tuple(change.what for change in patched.changes),
                places=frozenset(change.index + 1 for change in patched.changes),
                said=f"{TITLES.get(name, name)} — {_first([change.said or change.what for change in patched.changes])}",
                before=before, notes=tuple(_notes(card)), tasks=shop.tasks(card))
    if patched.holds:
        return replace(plan, holds=patched.holds)
    if frozen := [_place(change.index) for change in patched.changes if change.index in edited]:
        return replace(plan, holds=(f"{', '.join(frozen)} — правлено вручную: лист остался бы прежним",))
    why, ground = _ground(shop, card)
    if ground is None:
        return replace(plan, holds=(why,))
    try:
        built = shop.build(card, patched.recipe)
    except REFUSALS as error:
        return replace(plan, holds=(f"не собирается с исправлением: {error}",))
    after = sheet(built.document or {})
    holds = [*_unplanned(before, after, patched.changes), *_new_warnings(card.document or {}, built.document or {})]
    if not holds and _shown(ground.document) == _shown(built.document):
        holds.append("исправление не видно в ЭТК — рецепт изменился бы, а лист нет")
    drift = _other(card.document, ground.document)
    return replace(plan, verdict=HOLD if holds else CHANGE, holds=tuple(holds), recipe=patched.recipe, built=built, after=after,
                   other=_other(ground.document, built.document), listed=_changes(card.document, built.document, shop.library),
                   notes=(*plan.notes, *_gone_acceptances(card.document, built.document),
                          *([f"и без исправления пересборка обновила бы: {'; '.join(drift)}"] if drift else [])))


def _counted(lines: Iterable[object]) -> list[str]:
    return [f"{line}" + (f" ×{count}" if count > 1 else "") for line, count in Counter(str(line).strip() for line in lines).items()]


def _rough(before: Sheet, recipe: Mapping[str, Any], library: Library) -> Sheet:
    """The table of a recipe that does not build: its operations, strips, lengths and pieces; the rest is not known and is
    shown as it was."""
    known = {row.key: row for row in before.ops}
    ops = [{"code": library.code(op), "title": library.name(library.code(op))} for op in _ops(recipe)]
    drawn = sheet({"operations": ops, "build_config": recipe})

    def as_known(row: OpRow) -> OpRow:
        old = known.get(row.key)
        if old is None:
            return row
        return replace(row, minutes=old.minutes, setup=old.setup, crimps=old.crimps, title=old.title if old.code == row.code else row.title)
    return replace(drawn, kit=before.kit, scheme=before.scheme, ops=tuple(map(as_known, drawn.ops)))


_OPENED = {"recipe": "форма восстановлена по сборке", "seed": "форма засеяна по составу КБ — так она ближе к сборке"}


def _beside(stored: Mapping[str, Any], said: Iterable[object]) -> dict[str, Any]:
    """What the generator screen stores beside the recipe: the wording edition as the card has it (its words do not change by
    themselves) and, of the screen's own warnings, those the form still gives (`said`)."""
    still = {normalized_key(text) for text in said}
    kept = {WORDING_KEY: stored[WORDING_KEY]} if WORDING_KEY in stored else {}
    if FORM_WARNINGS_KEY in stored:
        kept[FORM_WARNINGS_KEY] = [text for text in stored[FORM_WARNINGS_KEY] or () if normalized_key(text) in still]
    return kept


def plan_replay(shop: Shop, card: ProjectTechcard, result: Mapping[str, Any]) -> Plan:
    """What the generator makes of one issued card today (`result` — tcGenRebuild.ts). Nobody touched the form, so a changed
    operation, strip, cut length, tube piece, crimp norm or kit row is a decision for the technologist, not for a tool — and
    whatever the issued recipe holds and the form does not bring back would be lost for good."""
    before = sheet(card.document or {})
    stored = card.inputs if isinstance(card.inputs, dict) and card.inputs else _recipe(card)
    opened = _OPENED.get(str(result.get("from")))
    known = {normalized_key(text) for text in (card.document or {}).get("warnings") or ()}
    said = _counted(text for text in result.get("warnings") or () if normalized_key(text) not in known)
    # The screen writes its own warnings into the ETK since 21.12.2026 and marks such a card with the wording edition: there one
    # that is not in the card is new. An older card never recorded them, so nobody can tell — it is said, not decided.
    recorded = WORDING_KEY in stored or FORM_WARNINGS_KEY in stored
    plan = Plan(card, HOLD, said="пересобрана генератором", before=before, tasks=shop.tasks(card), notes=(
        *([opened] if opened else []), *_notes(card), *(f"введённое время: {line}" for line in result.get("dropped") or ()),
        *(f"форма предупреждает, в выданной ЭТК этого нет: {line}" for line in said if not recorded)))
    lost = [*(f"не вернулось из выданной ЭТК: {line}" for line in result.get("lost") or ()),
            *(f"состав КБ вне операций: {line}" for line in result.get("outside") or ())]
    if not isinstance(result.get("config"), dict):
        return replace(plan, holds=(f"форма не собирается: {result.get('error') or 'генератор не вернул сборку'}", *lost))
    recipe = {**result["config"], **_beside(stored, result.get("warnings") or ())}
    values = recipe_changes(stored, recipe)
    lost += [f"потеряно из рецепта: {line}" for line in _grouped(item for item in values if _lost(item))]
    plan = replace(plan, values=tuple(_grouped(item for item in values if not _lost(item))))
    why = _ground(shop, card)[0]
    try:
        built = shop.build(card, recipe)
    except REFUSALS as error:
        return replace(plan, after=_rough(before, recipe, shop.library),
                       holds=(*([why] if why else []), f"не собирается заново: {error}", *lost))
    after = sheet(built.document or {})
    plan = replace(plan, recipe=recipe, built=built, after=after, other=_other(card.document, built.document),
                   listed=_changes(card.document, built.document, shop.library),
                   notes=(*plan.notes, *_gone_acceptances(card.document, built.document)))
    if not lost and _shown(card.document) == _shown(built.document):
        return replace(plan, verdict=SAME)
    diff = plan.diff
    rest = ("отрезки", diff.pieces), ("нормы обжима", diff.norms), ("комплект", diff.kit), ("схема ПФ", diff.scheme), (f"партия {diff.batch}", diff.batch)
    moved = [*diff.core, *(name for name, value in rest if value)]
    holds = [*([why] if why else []), *lost, *([f"без решения технолога изменились: {', '.join(moved)}"] if moved else []),
             *_new_warnings(card.document or {}, built.document or {}),
             *(f"новое предупреждение формы: {line}" for line in said if recorded)]
    return replace(plan, verdict=HOLD if holds else CHANGE, holds=tuple(holds))


# ── Rollback ──

def rollback_entry(plan: Plan, reason: str, now: datetime) -> dict[str, Any]:
    """The line of the rollback file: the recipe and the accepted warnings the card has now, and the marks to know it by."""
    card = plan.card
    return {
        "format": ROLLBACK_FORMAT, "card_id": str(card.id), "project": card.project, "item_index": card.item_index,
        "revision": card.revision, "at": now.isoformat(), "reason": reason, "inputs": card.inputs, "accepted": _accepted(card.document),
        "written": _digest(plan.recipe), "document": _digest(comparable_document(card.document)),
    }


def _json_line(entry: Mapping[str, Any]) -> str:
    """One line of the rollback file. JSON leaves U+2028, U+2029 and U+0085 as they are — a text pasted from a table has them —
    and many readers end a line there: escaped, the line stays one."""
    text = json.dumps(entry, ensure_ascii=False, default=str)
    return text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029").replace("\x85", "\\u0085")


def _keep(path: Path, line: str) -> None:
    """The line is on disk before its card is written. A write torn by a full disk or a power cut must not take the next card
    with it: every line starts on its own."""
    with path.open("ab+") as file:
        if file.tell():
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":
                file.write(b"\n")
        file.write(f"{line}\n".encode("utf-8"))
        file.flush()
        os.fsync(file.fileno())


def _is_entry(item: object) -> bool:
    return (isinstance(item, dict) and item.get("format") == ROLLBACK_FORMAT and isinstance(item.get("inputs"), dict)
            and isinstance(item.get("accepted"), list) and bool(item.get("card_id")) and bool(item.get("written")))


@dataclass(frozen=True)
class Torn:
    """An unfinished line of the rollback file — a full disk, a power cut, a cut-off copy — and what can still be read of it."""
    number: int
    project: str = ""
    item: str = ""
    revision: int = 0


_HEAD_OF_LINE = re.compile(r'"project": "([^"\\]+)", "item_index": "([^"\\]+)"(?:, "revision": (\d+),)?')


def read_rollback(path: Path) -> tuple[list[dict[str, Any]], tuple[Torn, ...]]:
    """(the entries, the torn lines): a torn line is skipped, the cards of the others still go back."""
    try:
        lines = path.read_bytes().split(b"\n")
    except OSError as error:
        raise RebuildRefused(f"Файл отката не прочитан: {error}") from error
    entries, torn = [], []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line.decode("utf-8")))
        except ValueError:
            head = _HEAD_OF_LINE.search(line.decode("utf-8", errors="replace"))
            torn.append(Torn(number, head[1], head[2], int(head[3] or 0)) if head else Torn(number))
    if not entries or not all(map(_is_entry, entries)):
        raise RebuildRefused(f"{path} — не файл отката этой команды")
    return entries, tuple(torn)


def plan_rollback(shop: Shop, card: ProjectTechcard, entry: Mapping[str, Any]) -> Plan:
    """The old recipe back — only over the recipe this command wrote: whatever was built since would be lost. A warning that
    was accepted and went with the change comes back accepted, as it was saved; the build refuses one it cannot bring back so."""
    said = f"возврат к рецепту ревизии {entry.get('revision')}"
    plan = Plan(card, HOLD, changes=(said,), said=said, before=sheet(card.document or {}), notes=tuple(_notes(card)),
                tasks=shop.tasks(card))
    if _digest(card.inputs) == _digest(entry["inputs"]):
        return replace(plan, verdict=SAME)
    if _digest(card.inputs) != entry.get("written"):
        return replace(plan, holds=("после записи карту пересобирали — рецепт уже другой, откат потерял бы эту работу",))
    recipe = deepcopy(dict(entry["inputs"]))
    kept = _accepted(card.document)
    restored = tuple(item for item in _rows(entry["accepted"]) if item not in kept)
    try:
        built = shop.build(card, recipe, restored)
    except REFUSALS as error:
        return replace(plan, holds=(f"откат не проходит: {error}",))
    if restored:
        said += f"; откат вернул принятые предупреждения с их автором и датой: {_first([_acceptance(item, shop.library) for item in restored])}"
    known = {normalized_key(text) for text in (card.document or {}).get("warnings") or ()}
    opened = [f"снова появится открытое предупреждение: {text}" for text in open_warnings(built.document) if normalized_key(text) not in known]
    whole = _digest(comparable_document(built.document)) == entry.get("document")
    note = ("документ станет точно таким, каким был" if whole else
            "документ соберётся по прежнему рецепту, но не точно таким, каким был: с тех пор менялись справочники, правила или сама карта")
    return replace(plan, verdict=CHANGE, recipe=recipe, built=built, after=sheet(built.document or {}), said=said, restored=restored,
                   other=_other(card.document, built.document), listed=_changes(card.document, built.document, shop.library),
                   notes=(note, *(f"вернётся принятое предупреждение: {_acceptance(item)}" for item in restored), *opened, *plan.notes))


# ── Report ──

def _table(before: Sheet, after: Sheet, touched: Iterable[int] = ()) -> list[str]:
    """Operations before → after: place, key, card, strip, tube pieces, minutes of the batch + set-up. «*» — the row differs or
    its operation is the one being changed."""
    old = {row.key: (index, row) for index, row in enumerate(before.ops, start=1)}
    new = {row.key: (index, row) for index, row in enumerate(after.ops, start=1)}
    lines = [("", "№", "ключ", "карта", "зачистка", "отрезки", "минуты", "операция")]
    for key in [*new, *(key for key in old if key not in new)]:
        (was, a), (now, b) = old.get(key, (None, None)), new.get(key, (None, None))
        cells = [_pair(getattr(a, name), getattr(b, name)) if a and b and getattr(a, name) != getattr(b, name) else getattr(b or a, name)
                 for name in ("code", "strip", "pieces", "time")] + [(b or a).title]
        if a is None or b is None:
            cells[0] = f"{cells[0]} — {'новая' if a is None else 'убрана'}"
        mark = "*" if a != b or was != now or now in touched else ""
        lines.append((mark, str(now) if was == now else _pair(was, now), key, *cells))
    widths = [min(max(len(line[column]) for line in lines), 48) for column in range(len(lines[0]) - 1)]
    return ["    " + "  ".join(cell.ljust(width) for cell, width in zip(line, [*widths, 0])).rstrip() for line in lines]


def _cut_list(lengths: Iterable[tuple[str, str]]) -> str:
    """«НВ4 1,5 красный 360 мм × 1, 210 мм × 1; …»: the cut lengths, by wire."""
    by_wire: dict[str, list[str]] = {}
    for wire, size in lengths:
        by_wire.setdefault(wire, []).append(size)
    return "; ".join(f"{wire} {', '.join(sizes)}" for wire, sizes in by_wire.items()) or "нет"


def _norm(kit: Mapping[str, Decimal | None], name: str) -> str:
    """How much of a kit row the batch takes; '' — the row is not there."""
    return "" if name not in kit else "без нормы" if kit[name] is None else _show(kit[name])


def _kit_list(kit: Mapping[str, Decimal | None]) -> str:
    return "; ".join(f"{name} {_norm(kit, name)}" for name in kit) or "нет строк"


def _part(title: str, lines: Sequence[str]) -> list[str]:
    return [f"  {title}:", *(f"    {line}" for line in lines)] if lines else []


def describe(plan: Plan, revision: int | None = None) -> str:
    """The card's part of the report: the verdict, the reasons in full, the table when anything in it moved."""
    card, diff = plan.card, plan.diff
    done = "изменить" if revision is None else f"записана ревизия {revision}"
    verdict = {CHANGE: done, SAME: "без изменений", HOLD: "ДЕРЖАТЬ"}[plan.verdict]
    lines = [f"── {_label(card)} · ревизия {card.revision} · {verdict}"]
    if plan.verdict == SAME:
        return lines[0]
    lines += [*(f"  {line}" for line in plan.changes), *(f"  ! {line}" for line in plan.holds)]
    if plan.before is not None and plan.after is not None:
        order = "порядок другой" if ORDER in diff.operations else "порядок прежний"
        if plan.changes or any((diff.operations, diff.strips, diff.pieces, diff.minutes)):
            lines += [f"  операции {len(plan.before.ops)} → {len(plan.after.ops)}, {order}:",
                      *_table(plan.before, plan.after, plan.places)]
        else:
            lines.append(f"  операции ({len(plan.after.ops)}), их карты и порядок, зачистки, отрезки и минуты те же")
        times = plan.before.time, plan.after.time
        lines.append(f"  минуты на партию {plan.after.batch or '—'}: {times[0] if times[0] == times[1] else _pair(*times)}")
        crimped = any(row.crimps for row in (*plan.before.ops, *plan.after.ops))
        lines += _part("нормы обжима", diff.norms) or (["  нормы обжима прежние"] if crimped else [])
        lines += _part("длины реза", diff.lengths) or [f"  длины реза прежние: {_cut_list(plan.after.lengths)}"]
        lines += _part("комплект", diff.kit) or [f"  комплект прежний: {_kit_list(plan.after.kit)}"]
        lines.append(f"  схема ПФ {'другая' if diff.scheme else 'прежняя'}")
        lines += [*_part("в рецепте", plan.values), *_part("в листе изменится", plan.other)]
    lines += [f"  · {line}" for line in plan.notes]
    if plan.tasks:
        lines.append(f"  · в работе {', '.join(plan.tasks)}: остаётся на своей ревизии — мастеру сказать отдельно")
    return "\n".join(lines)


def _counts(title: str, plans: Sequence[Plan]) -> str:
    return f"{title}: {len(plans)}" + (f" — {', '.join(_label(plan.card) for plan in plans)}" if plans else "")


# ── The run ──

Named = tuple[str, str]  # a card as people name it: the key of its project, its КБ


def _name(project: object, item: object) -> Named:
    return project_key(project), str(item or "").strip().upper()


def _named(card: ProjectTechcard) -> Named:
    return _name(card.project, card.item_index)


def _is_issued(card: ProjectTechcard) -> bool:
    return card.status is TechcardStatus.ISSUED and isinstance(card.document, dict)


@dataclass(frozen=True)
class Scope:
    """The cards asked for — whole projects, cards by name: the key they are found by → the words they were asked with.
    Nothing — every issued card."""
    projects: Mapping[str, str] = field(default_factory=dict)
    cards: Mapping[Named, str] = field(default_factory=dict)

    @staticmethod
    def of(projects: Sequence[str], cards: Sequence[str]) -> Scope:
        named = {}
        for text in cards:
            project, _, item = " ".join(str(text).replace("/", " ").split()).rpartition(" ")
            if not project:
                raise RebuildRefused(f"Карта «{text}» — нужны № проекта и КБ, например «100К. КБ1»")
            named[_name(project, item)] = text
        return Scope({project_key(text): text for text in projects}, named)

    def said(self, count: int) -> str:
        """The size of the scope in the words it was asked with: the first line of every run."""
        asked = [*(f"проект {text}" for text in self.projects.values()), *(f"карта {text}" for text in self.cards.values())]
        return f"выбрано выданных ЭТК: {count} — {', '.join(asked) or 'все'}"

    def takes(self, name: Named) -> bool:
        return not (self.projects or self.cards) or name[0] in self.projects or name in self.cards

    def pick(self, cards: Iterable[ProjectTechcard], absent: str = "Выданной ЭТК нет", known: Iterable[Named] = ()) -> list[ProjectTechcard]:
        """The issued cards of the scope. A project or a card asked for and not found is a refusal, not silence; `known` — the ones
        the caller answers for itself."""
        issued = {card.id: card for card in cards if _is_issued(card)}
        names = {*known, *map(_named, issued.values())}
        missing = [*(text for project, text in self.projects.items() if project not in {name[0] for name in names}),
                   *(text for card, text in self.cards.items() if card not in names)]
        if missing:
            raise RebuildRefused(f"{absent}: {', '.join(missing)}")
        chosen = [card for card in issued.values() if self.takes(_named(card))]
        return sorted(chosen, key=lambda card: (card.project, len(card.item_index), card.item_index))


@dataclass(frozen=True)
class Writing:
    """`--apply`: the reason of the journal and where the old recipes go (None — a rollback, the file it reads is enough)."""
    reason: str
    rollback_out: Path | None = None


Say = Callable[[str], None]


_ON_SIGNATURE = "держит: ТД на подписи — {}"


def _guarded(shop: Shop, card: ProjectTechcard, plan: Callable[[], Plan | None]) -> Plan | None:
    """One broken card must not stop the list — and is never written. Neither is a card while a ТД set of its project is being
    signed: the revision would take the set back to a draft (`td_auto.auto_issue`), and no rollback gives the stage back."""
    try:
        made = plan()
    except Exception as error:  # noqa: BLE001
        made = Plan(card, HOLD, (f"проверка карты упала — {type(error).__name__}: {error}",), tasks=shop.tasks(card))
    if made is None or made.verdict == SAME or not (signing := shop.signing(card)):
        return made
    return replace(made, verdict=HOLD, holds=(*made.holds, _ON_SIGNATURE.format(signing)))


def _journal(plan: Plan, reason: str) -> str:
    """The reason of the revision, printed in the ТД «Лист регистрации изменений»: why — in the words of `--reason` — which fix, what
    changed on the sheet. Each part is made without operation codes. Never longer than a notice may be; the change list has
    everything."""
    what = _on_sheet(plan.listed, (plan.built.document or {}) if plan.built is not None else {})
    line = f"{reason}: {plan.said}" + (f"; на листе изменилось: {what}" if what else "")
    return line if len(line) <= MAX_TEXT else line[:MAX_TEXT - 1] + "…"


def _write(shop: Shop, plan: Plan, writing: Writing) -> ProjectTechcard:
    """One card through the usual build."""
    card = plan.card

    def last_check(uow: Any) -> None:
        """In the transaction of the build, right before it saves: from here to the commit nobody else saves the card or sends a ТД
        set of its project for signature. The locks go in the order every writer takes them — the project, the card, its ТД
        sets — so two of them wait for each other in turn. The old recipe is on disk before anything is written."""
        lock_project_run(uow.session, card.project)
        version = select(ProjectTechcardRow.version).where(ProjectTechcardRow.id == card.id).with_for_update(key_share=True)
        if uow.session.scalar(version) != card.version:
            raise StaleDataError("the card was saved since the build read it")
        if signing := _signing(uow.session, card.project, lock=True):
            raise RebuildRefused(_ON_SIGNATURE.format(signing))
        if writing.rollback_out is not None:
            _keep(writing.rollback_out, _json_line(rollback_entry(plan, writing.reason, shop.now)))
    command = replace(shop.command(card, plan.recipe or {}, plan.restored), changes=plan.listed or None,
                      reason=_journal(plan, writing.reason), before_save=last_check)
    return auto_build_project_techcard(command, shop.techcards())


def _refusal(error: Exception) -> str:
    """Why a card was not written; one somebody saved between the read and the write is a stale row for the database."""
    if isinstance(error, StaleDataError):
        return "карту изменили одновременно с этой записью"
    return str(error) or type(error).__name__


def _finish(shop: Shop, plans: Sequence[Plan], writing: Writing | None, say: Say) -> int:
    code, written = 0, 0
    for plan in plans:
        if plan.verdict == SAME:
            if plan.values:
                say(f"── {_label(plan.card)} · лист тот же, ревизия не нужна; в рецепте: {'; '.join(plan.values)}")
            continue
        if writing is None or plan.verdict == HOLD:
            say(describe(plan) + (f"\n  в журнал: {_journal(plan, '<причина>')}" if plan.verdict == CHANGE else ""))
            continue
        try:
            saved = _write(shop, plan, writing)
        except Exception as error:  # noqa: BLE001 — one card is one transaction: this one stays as it was, the others go on
            say(f"── {_label(plan.card)} · НЕ ЗАПИСАНА: {_refusal(error)}")
            code = 1
            continue
        written += 1
        say(f"{describe(plan, saved.revision)}\n  в журнале: {_journal(plan, writing.reason)}")
        if plan.built is not None and comparable_document(saved.document) != comparable_document(plan.built.document):
            say("  ! записан не тот документ, что показан, — откройте ЭТК и сверьте")
            code = 1
    change, same, hold = ([plan for plan in plans if plan.verdict == verdict] for verdict in (CHANGE, SAME, HOLD))
    say("== Итог")
    if writing is None:
        say(_counts("Изменить", change))
    else:
        say(f"Записано: {written} из {len(change)}")
    say(_counts("Держать", hold))
    if same:
        say(_counts("Без изменений", same))
    if writing is None:
        say("Проверка без записи: в базе ничего не изменилось.")
    elif written and writing.rollback_out is not None:
        say(f"Прежние рецепты — {writing.rollback_out}")
    return 1 if writing is not None and hold else code


def run_patch(shop: Shop, name: str, scope: Scope, writing: Writing | None = None, say: Say = print) -> int:
    with shop.techcards() as uow:
        cards = scope.pick(uow.techcards.list())
    say(f"== patch {name}: {scope.said(len(cards))}")
    plans = [plan for card in cards if (plan := _guarded(shop, card, lambda card=card: plan_patch(shop, card, name))) is not None]
    say(f"Касается карт: {len(plans)}")
    return _finish(shop, plans, writing, say)


def _answers(generator: Callable[[dict[str, Any]], dict[str, Any]], payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """What the form in Node.js answered, by card. No answer or a broken one is a refusal in words: nothing was written yet."""
    try:
        items = generator(payload)["items"]
        results = {item["key"]: item for item in items}
    except subprocess.TimeoutExpired as error:
        raise RebuildRefused(f"Генератор в Node.js не ответил за {error.timeout:.0f} с — ничего не записано; "
                             "возьмите карты частями: --project") from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise RebuildRefused(f"Ответ генератора в Node.js не прочитан — ничего не записано ({type(error).__name__}: {error})") from error
    if any("from" not in item for item in items):
        # A bundle older than this command does not know the mode: it generates the cards anew, which is not what they are.
        raise RebuildRefused("Собранный генератор старше этой команды — соберите заново: cd frontend; npm run build:tcgen")
    return results


def run_replay(shop: Shop, generator: Callable[[dict[str, Any]], dict[str, Any]], scope: Scope, writing: Writing | None = None, *,
               from_recipe: bool = False, bom: Callable[[Kitset, KitAssembly], dict[str, Any]] | None = None, say: Say = print) -> int:
    """`generator` — the form in Node.js (`techcards_all.node_generator`), `bom` — the kit as the form gets it (`form_bom`)."""
    if from_recipe and writing is not None:
        raise RebuildRefused("replay --from-recipe — только пробный прогон: форма восстановлена по рецепту и может терять данные")
    with shop.techcards() as uow:
        issued = scope.pick(uow.techcards.list())
    built = [card for card in issued if _recipe(card).get("ops") and _recipe(card).get("mode") != MANUAL_MODE]
    cards = [card for card in built if (_form(_recipe(card)) is None) == from_recipe]
    say(f"== replay{' --from-recipe' if from_recipe else ''}: {scope.said(len(issued))}")
    say(f"{'Без сохранённой формы' if from_recipe else 'С сохранённой формой'}, проверяю карт: {len(cards)}")
    read = bom or form_bom(shop, None)
    items = [{"key": str(card.id), "item_index": card.item_index, "document": card.document, "bom": read(kitset, assembly)}
             for card in cards for kitset, assembly in [shop.assembly(card)] if kitset is not None and assembly is not None]
    results = _answers(generator, {"mode": "rebuild", "refs": form_references(shop), "items": items}) if items else {}

    def plan(card: ProjectTechcard) -> Plan:
        if (result := results.get(str(card.id))) is None:
            return Plan(card, HOLD, ("состав КБ не найден — форме не из чего открыться",), before=sheet(card.document or {}),
                        tasks=shop.tasks(card))
        return plan_replay(shop, card, result)
    plans = [_guarded(shop, card, lambda card=card: plan(card)) for card in cards]
    code = _finish(shop, plans, writing, say)
    moved = [item for item in plans if item.after is None or item.diff.core]
    say(f"Операции, зачистки и длины реза те же: {len(plans) - len(moved)} из {len(plans)}")
    if moved:
        say("Меняются: " + "; ".join(f"{_label(item.card)} ({', '.join(item.diff.core) or 'не собирается'})" for item in moved))
    warned = [card for card in issued if open_warnings(card.document)]
    say(f"Экран не даст пересобрать, пока открыты предупреждения: {len(warned)} из {len(issued)}")
    if rest := len(built) - len(cards):
        say(f"С сохранённой формой: {rest} — replay без --from-recipe" if from_recipe
            else f"Без сохранённой формы: {rest} — replay --from-recipe, только пробный прогон")
    return code


def _torn_said(line: Torn, cards: Iterable[ProjectTechcard]) -> tuple[str, bool]:
    """(what is known of the card of a torn line, is it settled). A line is on disk whole before its card is written: a card
    still on the revision of the line was not written. Anything else is for the journal of the card to say."""
    said = f"строка {line.number} файла отката оборвана"
    if not line.project:
        return f"{said}, карту по ней не узнать — сверьте журнал ревизий карт, которые писали последними", False
    same = next((card for card in cards if _named(card) == _name(line.project, line.item)), None)
    if same is not None and same.revision == line.revision:
        return f"{said} ({line.project} {line.item}): карта осталась на ревизии {same.revision}, её не записывали — возвращать нечего", True
    return f"{said} ({line.project} {line.item}): в откате этой карты нет — сверьте её журнал ревизий", False


def run_rollback(shop: Shop, entries: Sequence[Mapping[str, Any]], scope: Scope, writing: Writing | None = None,
                 say: Say = print, torn: Sequence[Torn] = ()) -> int:
    of_card = {str(entry["card_id"]): entry for entry in entries}
    with shop.techcards() as uow:
        everything = uow.techcards.list()
    cards = {str(card.id): card for card in everything if str(card.id) in of_card}
    # A card of the file with nothing to put the old recipe on: deleted since, or no issued ETK any more.
    lost = {key: _name(entry.get("project"), entry.get("item_index")) for key, entry in of_card.items()
            if key not in cards or not _is_issued(cards[key])}
    chosen = scope.pick(cards.values(), "В файле отката нет", lost.values())
    say(f"== rollback: карт в файле {len(of_card)}, {scope.said(len(chosen))}")
    left: list[str] = []  # what was asked for and does not go back
    for line in torn:
        said, settled = _torn_said(line, everything)
        say(f"── {said}")
        if not settled and (not line.project or scope.takes(_name(line.project, line.item))):
            left.append(f"строка {line.number} файла")
    for key, name in sorted(lost.items(), key=lambda item: item[1]):
        label = f"{of_card[key].get('project')} {of_card[key].get('item_index')}"
        say(f"── {label} · {'ЭТК сейчас не выдана' if key in cards else 'карты больше нет'} — прежний рецепт возвращать некуда")
        if scope.takes(name):
            left.append(label)
    plans = [_guarded(shop, card, lambda card=card: plan_rollback(shop, card, of_card[str(card.id)])) for card in chosen]
    code = _finish(shop, plans, writing, say)
    if left:
        say(f"Не возвращаются: {', '.join(left)}")
    return 1 if writing is not None and left else code


# ── What the generator form reads ──

def form_references(shop: Shop) -> dict[str, Any]:
    """The references of the generator form (`TcGenerator.loadRefs`): those of the batch generation with the lugs told from the
    contacts, plus БД.МАТ and the coax cable cards, which only the form reads. A row «В архив» is there while no active one has
    its key (`resolvable_records`, as the build reads the bases): what a card already names is found, an archived row never wins
    over an active one; contacts, lugs and materials carry the mark, so the form does not offer them for a new choice."""
    from app.modules.references.api import coax_cards
    from app.workflows.techcards_all import generator_refs

    refs = generator_refs(shop.techcards, shop.references)
    if shop.references is None:
        return refs
    with shop.references() as uow:
        shelved = archived_record_reasons(uow)

        def rows(tabs: Any) -> list[Any]:
            return sorted(resolvable_records(uow.tech_operations.list(tab=tabs, query="", limit=5000), shelved), key=lambda item: item.id in shelved)
        refs["ter"] = [{"id": str(item.id), "fields": item.fields, "ter_kind": item.ter_kind, **({"archived": True} if item.id in shelved else {})}
                       for item in rows(TERMINAL_TABS)]
        materials = rows(MATERIAL_TABS)
        refs["mat"] = [item.fields for item in materials if item.id not in shelved]
        refs["mat_archived"] = [item.fields for item in materials if item.id in shelved]
    refs["coax_cards"] = coax_cards(None, shop.references)["cards"]
    return refs


def form_bom(shop: Shop, fulfillment: Callable[[], Any] | None) -> Callable[[Kitset, KitAssembly], dict[str, Any]]:
    """The kit as the form gets it (GET …/kitsets/{project}/bom/{index}) — but the calculation sheet is never read from Google and
    nothing is remembered in the kit: the saved rows, else none (a restored form has its own lengths)."""
    from app.workflows import project_kitset as flow
    from app.workflows.item_names import reference_records

    units = flow.material_units(reference_records(shop.references))
    names: list[Any] = []

    def read(kitset: Kitset, assembly: KitAssembly) -> dict[str, Any]:
        if not names:  # the references and every lot with a balance: the same for all kits, read once
            names.append(flow.bom_names(kitset, shop.references, fulfillment))
        return flow.generator_bom(kitset, assembly, [dict(row) for row in assembly.calc_ops or ()], names[0], reference_units=units)
    return read


# ── CLI ──

def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Пересобрать или исправить выданные ЭТК; без --apply — только показать, что изменится.")
    parser.add_argument("mode", nargs="?", choices=("replay", "patch"))
    parser.add_argument("name", nargs="?", choices=tuple(PATCHES), help="с patch: какое исправление")
    parser.add_argument("--rollback", type=Path, metavar="FILE", help="вернуть прежние рецепты из файла, записанного --rollback-out")
    parser.add_argument("--from-recipe", action="store_true", help="с replay: карты без сохранённой формы (только пробный прогон)")
    parser.add_argument("--project", action="append", default=[], help="карты этого № проекта (можно несколько)")
    parser.add_argument("--card", action="append", default=[],
                        help="эта карта: «№ КБn» (можно несколько); вместе с --project — и она тоже, только в пробном прогоне")
    parser.add_argument("--apply", action="store_true", help="записать: либо названные карты (--card), либо один проект (--project)")
    parser.add_argument("--actor", default="", metavar="LOGIN",
                        help="с --apply: логин сотрудника с правом править «Техкарты проектов» — автор ревизий и записи в аудите")
    parser.add_argument("--reason", default="", help="с --apply: причина для журнала ревизий")
    parser.add_argument("--rollback-out", type=Path, metavar="FILE",
                        help="с --apply: куда сохранить прежние рецепты — новый файл; на сервере в /app/data/import")
    return parser


def _checked(parser: argparse.ArgumentParser, args: argparse.Namespace) -> Writing | None:
    if (args.mode is None) == (args.rollback is None):
        parser.error("нужно одно из: replay, patch <имя>, --rollback FILE")
    if (args.mode == "patch") != (args.name is not None):
        parser.error("patch — с именем исправления, replay — без него")
    if args.from_recipe and (args.mode != "replay" or args.apply):
        parser.error("--from-recipe — только с replay и только пробный прогон")
    if not args.apply:
        if args.reason or args.rollback_out or args.actor:
            parser.error("--actor, --reason и --rollback-out — только с --apply")
        return None
    if args.card and args.project:
        parser.error("--apply: либо --card, либо один --project")
    if not args.actor.strip():
        parser.error("--apply требует --actor: логин того, кто отвечает за запись, — он автор ревизий")
    if not args.reason.strip():
        parser.error("--apply требует --reason: причина остаётся в журнале ревизий")
    if args.rollback is not None:
        if args.rollback_out is not None:
            parser.error("--rollback пишет по файлу отката; --rollback-out ему не нужен")
        return Writing(args.reason.strip())
    if args.rollback_out is None:
        parser.error("--apply требует --rollback-out: прежние рецепты для отката")
    if args.rollback_out.exists() or not args.rollback_out.parent.is_dir():
        parser.error(f"--rollback-out {args.rollback_out}: нужен новый файл в существующей папке")
    if not args.card and len(args.project) != 1:
        parser.error("--apply: либо --card, либо один --project — все карты сразу команда не пишет")
    return Writing(args.reason.strip(), args.rollback_out)


def _employee(state: Any, login: str) -> Actor:
    """Who answers for the write: the author of its revisions and of the audit events — somebody the API would let revise an issued
    card (`may_revise`). A login alone says nothing: everybody of the staff import has one."""
    with state.identity_uow_factory() as uow:
        found = uow.identity.credentials_for_login(login)
    if found is None or not found[0].active:
        raise RebuildRefused(f"Сотрудника с логином «{login}» нет или вход ему закрыт — укажите в --actor того, кто отвечает за запись")
    person = found[0]
    if person.id not in {editor.id for editor in section_editors("techcards", state.identity_uow_factory())}:
        raise RebuildRefused(f"--actor {login} ({person.name}) не может быть автором ревизий. {REVISE_DENIED}")
    return Actor(id=person.id, name=person.name, department=person.department)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    writing = _checked(parser, args)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from types import SimpleNamespace

    from app.database import configure_database
    from app.modules.production.domain import ProductionStatus
    from app.workflows.techcards_all import GeneratorUnavailable, node_generator

    holder = SimpleNamespace(state=SimpleNamespace())
    engine = configure_database(holder, url)
    state = holder.state
    try:
        scope = Scope.of(args.project, args.card)
        entries, torn = read_rollback(args.rollback) if args.rollback else ([], ())
        actor = _employee(state, args.actor.strip()) if writing is not None else Actor(id=uuid.uuid4(), name=ACTOR_NAME, department="")
        generator = node_generator() if args.mode == "replay" else None
        with state.production_uow_factory() as uow:
            running = uow.production.with_status(ProductionStatus.RUNNING)
        shop = Shop.open(state.techcards_uow_factory, state.references_uow_factory, actor, shop_now(), running)
        if generator is not None:
            return run_replay(shop, generator, scope, writing, from_recipe=args.from_recipe,
                              bom=form_bom(shop, state.fulfillment_uow_factory))
        if args.rollback:
            return run_rollback(shop, entries, scope, writing, torn=torn)
        return run_patch(shop, args.name, scope, writing)
    except (RebuildRefused, GeneratorUnavailable) as error:
        print(str(error), file=sys.stderr)
        return 2
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
