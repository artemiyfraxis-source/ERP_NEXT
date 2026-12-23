"""The ETK refresh job (owner, 19.10.2026): cards must not need a manual «Пересобрать». A reference, a template or a
builder-rule change issues a NEW REVISION of every affected issued card by itself — each revision a frozen full
document, the technologist's hand edits kept (`etk_derive.derive` applies the overrides).

Triggers enqueue a row in `techcard_refresh_requests` inside the transaction of the change itself (`before_flush`
listener below: any write to a reference or template table, whichever code path made it). The job takes every pending
request as one batch — a card gets one revision per run, not one per edited cell — loads the references once, derives
every card that has `inputs`, and compares with the stored document:

    different  → issued card: revision N+1 (`source='auto'`, `diff`, journal reason); draft: refreshed in place
    same       → nothing (the hash is stamped when it was missing)
    only the reason of a missing crimp norm is new → issued card: no revision, the reason joins the card's own `warnings` (the
                 revision's frozen copy stays); a line of the report, a journal event, «Проверить нормы обжима» of the home page
    conflicts  → saved operations, routes or sketches cannot be mapped: keep the previous document and revision;
                 set `review_note` «нужна проверка технолога: …». `template_changed` is a journal note only.
                 A hand edit or sketch saved for other assembly sizes (`dimension_changed`, «Длина изменилась —
                 проверьте инструкцию») is kept and the revision goes out, with the same review note.

One runner at a time (a Postgres advisory lock; a process lock on SQLite). A card whose `version` moved under the job
(an edit form saved meanwhile) is skipped and its requests stay pending for the next run. Production tasks keep the
revision they were launched with (`etk_read.pinned_card`).

    python -m app.workflows.etk_refresh [--dry-run] [--all] [--only-reason norms | --skip-reason norms]

`--dry-run` writes nothing and prints per card: would-revise / unchanged / conflict, with every change «было → стало»,
and the totals (per project too). `--all` checks every card even without pending requests (a deploy with a changed
builder). The outbox worker and the deploy step run it live only when `ETK_AUTO_REVISION=1`; otherwise the deploy step
is a dry-run, the worker stays out.

Time norms of БД.ОП (walkthrough 21.12, TC-03): a refresh brings them to issued cards (`techcard_build.
enrich_operation_norms`) only when `ETK_NORM_REFRESH=1` — so the release of this code changes nothing by itself, and the
first norm pass (every card whose stored norms differ from today's reference) is its own, rehearsed step:
`--only-reason norms` — only the cards the norms change (implies `--all`; pending requests stay pending);
`--skip-reason norms` — the norms stay as stored whatever the flag says."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
import logging
import os
import sys
import threading
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import event, select, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from app.modules.references.domain import TERMINAL_TABS, ReferenceKind
from app.modules.references.infrastructure import ETK_REFRESH_FLAG, ReferenceEntryRow, SqlAlchemyReferencesUnitOfWork
from app.modules.references.coax_vswr import STATUS_OK, assembly_loss_norm
from app.modules.techcards import etk_derive
from app.modules.techcards.etk_builder import EQUIPMENT_ID, missing_norms, quiet_warning_identity, tells_of_norm
from app.modules.techcards.etk_derive import (
    BUILD_FAILED, MISSING_OPERATION, NO_INPUTS, ROUTE_NOT_APPLIED, TEMPLATE_CHANGED, normalized_key, open_warnings,
)
from app.modules.techcards.infrastructure import ProjectTechcardRow, RefreshRequestRow, SqlAlchemyTechcardsUnitOfWork
from app.modules.techcards.project_cards import (
    REVIEW_NOTE_PREFIX, OperationSketch, ProjectTechcard, TechcardRevision, TechcardStatus,
    TechcardValidationError, operation_key, stale_manual_content,
)
from app.shared.clock import shop_now
from app.shared.events import AuditEvent
from app.shared.notifications import TECHNOLOGIST_AUDIENCE, notification_requested, publish_notification
from app.shared.identity import Actor
from app.workflows import td_auto
from app.workflows.techcard_build import Refs, accept_norms, load_refs, norms_checkable, with_technology

ENV_FLAG = "ETK_AUTO_REVISION"
NORMS_FLAG = "ETK_NORM_REFRESH"
# At most this many cards get a norm revision in one run (each also re-issues its ТД set, `td_auto.on_revision`): the
# rest — oldest cards first — wait for the next run, their requests stay pending (review of #1536).
NORMS_MAX_FLAG = "ETK_NORM_REFRESH_MAX"
NORMS_MAX_DEFAULT = 20
REASON_NORMS = "norms"  # the CLI name of the БД.ОП time norms reason
ACTOR_NAME = "автоматическое обновление ЭТК"
NOTE_PREFIX = REVIEW_NOTE_PREFIX
REASON_REFERENCE, REASON_TEMPLATE, REASON_BUILDER = "reference", "template", "builder"
_LOCK_KEY = 7_540_190_001
_PROCESS_LOCK = threading.Lock()

# Tables whose write makes the stored cards due for a check (the reference bases the enrichers read; the operation
# template library the builder fills the cards from).
REFERENCE_TABLES = frozenset({
    "reference_entries", "tech_operation_records", "tech_operation_snapshots", "wire_gauges", "hookup_wires",
    "coax_cables", "coax_cable_layers", "coax_cable_connectors", "coax_cable_markers", "coax_cable_attenuation",
    "coax_cable_aliases", "equipment_models", "equipment_template_tools",
    "equipment_machines", "equipment_measuring_units", "equipment_support_units",
    "equipment_applicators", "equipment_dies", "equipment_tools",
    "heat_shrink_records", "covering_records", "lug_records", "terminal_records", "coax_connector_records",
    "wire_records", "coax_cable_records", "multi_cable_records", "lan_cable_records",
    "coax_dia_records", "awg_dia_records", "consumable_records",
})
TEMPLATE_TABLES = frozenset({"techcard_operation_templates", "techcard_operation_template_snapshots"})
# Keys that only say WHICH record a row is (the equipment model of an «Оборудование» row and of the coax machine,
# migration 0171), never what the card says: a card whose content is the same and only gained or lost them is unchanged —
# no revision, no refreshed draft. A rename of the model changes the shown name, and that is a change.
IDENTITY_KEYS = frozenset({EQUIPMENT_ID})


def without_identity(value: Any) -> Any:
    """A copy of a document (or any part of it) without the identity keys at any depth — what `evaluate` compares."""
    if isinstance(value, Mapping):
        return {key: without_identity(item) for key, item in value.items() if key not in IDENTITY_KEYS}
    if isinstance(value, list):
        return [without_identity(item) for item in value]
    return value


def auto_revision_enabled() -> bool:
    return os.getenv(ENV_FLAG, "").strip() == "1"


def norm_refresh_enabled() -> bool:
    return os.getenv(NORMS_FLAG, "").strip() == "1"


def norm_refresh_cap() -> int:
    try:
        return max(0, int(os.getenv(NORMS_MAX_FLAG, "").strip() or NORMS_MAX_DEFAULT))
    except ValueError:
        return NORMS_MAX_DEFAULT


# ── Triggers ──

def _touched(session: Session) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {REASON_REFERENCE: set(), REASON_TEMPLATE: set()}
    changed = [*session.new, *session.deleted, *(item for item in session.dirty if session.is_modified(item))]
    for item in changed:
        table = getattr(getattr(item, "__table__", None), "name", None)
        if isinstance(item, ReferenceEntryRow) and item.kind == ReferenceKind.RECORD_ARCHIVE.value:
            # «В архив» of a record is bookkeeping: what the build resolves changes only with another record of the same
            # key — then the archive command raises `ETK_REFRESH_FLAG` itself (references.application.set_record_archived)
            continue
        if table in REFERENCE_TABLES:
            found[REASON_REFERENCE].add(table)
        elif table in TEMPLATE_TABLES:
            found[REASON_TEMPLATE].add(table)
    if session.info.pop(ETK_REFRESH_FLAG, False):
        found[REASON_REFERENCE].add("reference_entries")
    return found


def _enqueue_on_flush(session: Session, _context: object, _instances: object) -> None:
    """A reference or template write queues one refresh request in the same transaction. One pending request per
    reason is enough: the job works in batches."""
    touched = _touched(session)
    for reason, tables in touched.items():
        if not tables:
            continue
        if any(isinstance(item, RefreshRequestRow) and item.reason == reason for item in session.new):
            continue
        with session.no_autoflush:
            pending = session.scalar(select(RefreshRequestRow.id).where(
                RefreshRequestRow.reason == reason, RefreshRequestRow.processed_at.is_(None)).limit(1))
        if pending is None:
            session.add(RefreshRequestRow(
                id=uuid4(), reason=reason, payload={"tables": sorted(tables)}, created_at=shop_now()))


event.listen(Session, "before_flush", _enqueue_on_flush)


def enqueue_builder_check(session: Session, now: datetime) -> None:
    """Queue a check for a changed builder (the deploy step)."""
    session.add(RefreshRequestRow(
        id=uuid4(), reason=REASON_BUILDER, payload={"builder_hash": etk_derive.builder_hash()}, created_at=now))


# ── One card ──

@dataclass(frozen=True)
class CardResult:
    card_id: UUID
    label: str
    status: str  # revised | refreshed | unchanged | conflict | skipped | failed | deferred (norm cap of the run)
    changes: tuple[dict[str, str], ...] = ()
    conflicts: tuple[dict[str, str], ...] = ()
    revision: int | None = None
    told: tuple[str, ...] = ()  # reasons of crimp norms named for the first time: in the card's warnings, without a revision

    def line(self) -> str:
        names = ", ".join(dict.fromkeys(item["field"] for item in self.changes)) or "—"
        one = lambda value: " / ".join(part.strip() for part in str(value or "").splitlines() if part.strip()) or "—"  # noqa: E731
        head = {
            "revised": "было бы выпущено" if self.revision is None else f"выпущена ревизия {self.revision}",
            "refreshed": "черновик обновлён", "unchanged": "без ревизии" if self.told else "без изменений",
            "conflict": "нужна проверка технолога",
            "skipped": "пропущена (правили во время запуска) — в следующий раз", "failed": "ошибка",
            "deferred": "ревизия по нормам — в следующий запуск (предел запуска)",
        }[self.status]
        text_ = f"{self.label}: {head}" + (f"; причина названа впервые: {'; '.join(self.told)}" if self.told else "")
        if self.changes:
            text_ += f" — {names}"
        for item in self.conflicts:
            text_ += f"\n    ! {item['message']}" + (f" [{item['operation_key']}]" if item["operation_key"] else "")
        for item in self.changes:
            text_ += f"\n    {item['label']}: {item['field']}: было {one(item['old'])} → стало {one(item['new'])}"
        return text_


@dataclass(frozen=True)
class Context:
    refs: Refs
    templates: tuple[Any, ...]
    commit: str
    snapshot: Mapping[str, Any] | None
    builder: str
    reason: str  # REASON_REFERENCE | REASON_BUILDER: what the journal names
    now: datetime
    norms: bool = False  # bring the БД.ОП time norms (`with_technology(norms=True)`)
    only_norms: bool = False  # touch only the cards whose norms change


def _effective_overrides(card: ProjectTechcard) -> dict[str, Any]:
    """The stored overrides plus what an older card kept only in its document: operations hand-edited before the
    overrides existed (`manual_operation_keys`) and a hand-cut ПФ scheme — a rebuild must never lose them."""
    overrides = {name: dict(value) if isinstance(value, Mapping) else value for name, value in (card.overrides or {}).items()}
    document = card.document or {}
    edits = dict(overrides.get("operations") or {})
    versions = (document.get("source") or {}).get("templates") or {}
    by_key = {}
    for op in document.get("operations") or []:
        try:
            by_key[operation_key(op)] = op
        except Exception:  # noqa: BLE001 — an operation without a key cannot carry an edit
            continue
    for key in card.manual_operation_keys:
        known = edits.get(key)
        if key in by_key and not (isinstance(known, Mapping) and isinstance(known.get("operation"), Mapping)):
            # An entry without the operation holds only the sizes it was made for (project_cards.stale_manual_content).
            edits[key] = {**(known if isinstance(known, Mapping) else {}), "operation": by_key[key],
                          "base_template_version": versions.get(str(by_key[key].get("template_id") or "").strip(), "")}
    if edits:
        overrides["operations"] = edits
    if "route" not in overrides:
        route = etk_derive.route_override(document)
        if route is not None:
            overrides["route"] = route
        elif isinstance(document.get("route"), Mapping) and document["route"].get("source") == "manual":
            # An invalid saved membership must not quietly give way to a generated route.
            overrides["route"] = {"blocks": [{"key": "unmapped", "ops": ["unmapped-saved-route"]}], "edges": []}
    return overrides


def _label(card: ProjectTechcard) -> str:
    return f"{card.project} {card.item_index}".strip()


def _what(changes: list[dict[str, str]]) -> str:
    names = list(dict.fromkeys(item["field"] for item in changes))
    shown = ", ".join(names[:4]) + (" и др." if len(names) > 4 else "")
    return shown or "документ"


def _journal_reason(ctx: Context, changes: list[dict[str, str]], soft: list[dict[str, str]]) -> str:
    day = ctx.now.strftime("%d.%m.%Y")
    norms = [item for item in changes if etk_derive.is_norm_change(item)]
    if norms:
        rest = [item for item in changes if not etk_derive.is_norm_change(item)]
        reason = f"обновлено по справочнику операций: нормы времени ({day})"
        if rest:
            reason += f"; также: {_what(rest)}"
    elif ctx.reason == REASON_BUILDER:
        reason = f"обновлено по правилам сборки ({day})"
    else:
        reason = f"обновлено по справочнику: {_what(changes)} ({day})"
    letters = next((item for item in changes if item.get("field") == etk_derive.END_LETTERS_FIELD), None)
    if letters is not None and ctx.reason == REASON_BUILDER:
        reason += f"; буквы концов: {letters['old']} → {letters['new']}"
    if soft:
        reason += "; шаблон операции изменился после правки технолога — правка оставлена как была"
    return reason


def evaluate(
    card: ProjectTechcard, ctx: Context, *, rename_reason: str | None = None,
    saved_sketch_keys: Sequence[str] = (), saved_sketches: Sequence[OperationSketch] | None = None,
) -> tuple[ProjectTechcard | None, TechcardRevision | None, CardResult]:
    """(the card to save or None, the revision to add or None, the result). Pure: nothing is written here.
    `rename_reason` — a deliberate rename of operations: when the document differs only in operation titles (which
    `document_diff` ignores), those titles alone make the revision, journaled with this reason. `saved_sketches` — the
    card's sketches (their keys join `saved_sketch_keys`), checked for a changed assembly size too; None — not given,
    their size records stay as they are."""
    label = _label(card)
    saved_sketch_keys = tuple(dict.fromkeys([*saved_sketch_keys, *(sketch.operation_key for sketch in saved_sketches or ())]))
    overrides = _effective_overrides(card)
    document, conflicts = etk_derive.derive(
        card.inputs, overrides, lambda config: with_technology(config, refs=ctx.refs, norms=ctx.norms)[0], ctx.templates,
        operation_library_commit=ctx.commit, technology_source=ctx.snapshot, previous_document=card.document)
    if ctx.only_norms and (document is None or not etk_derive.norm_updates(document)):
        return None, None, CardResult(card.id, label, "unchanged")  # the norm pass leaves every other card alone
    if document is None:
        kinds = {item["kind"] for item in conflicts}
        if NO_INPUTS in kinds:
            return None, None, CardResult(card.id, label, "unchanged")
        note = NOTE_PREFIX + "; ".join(item["message"] for item in conflicts)
        result = CardResult(card.id, label, "conflict", conflicts=tuple(conflicts))
        if card.review_note == note:
            return None, None, result
        return replace(card, review_note=note, version=card.version + 1, updated_at=ctx.now), None, result
    hard = [item for item in conflicts if item["kind"] in (MISSING_OPERATION, ROUTE_NOT_APPLIED, etk_derive.THERMAL_OVERRIDE)]
    for key in (*card.manual_operation_keys, *saved_sketch_keys):
        if etk_derive.resolved_operation_key(key, document) is None:
            hard.append({"kind": MISSING_OPERATION, "operation_key": key,
                         "message": "сохранённая правка или эскиз не сопоставлены с операцией — требуется проверка технолога"})
    sketch_targets = [etk_derive.resolved_operation_key(key, document) for key in saved_sketch_keys]
    if len(set(sketch_targets)) != len(sketch_targets):
        hard.append({"kind": MISSING_OPERATION, "operation_key": "",
                     "message": "несколько эскизов сопоставлены с одной операцией — требуется проверка технолога"})
    if any(item["kind"] in (MISSING_OPERATION, ROUTE_NOT_APPLIED) for item in hard):
        note = NOTE_PREFIX + "; ".join(dict.fromkeys(item["message"] for item in hard))
        result = CardResult(card.id, label, "conflict", conflicts=tuple(hard))
        if card.review_note == note:
            return None, None, result
        return replace(card, review_note=note, version=card.version + 1, updated_at=ctx.now), None, result
    try:
        overrides = etk_derive.migrated_overrides(overrides, document)
    except TechcardValidationError as error:
        note = NOTE_PREFIX + str(error)
        result = CardResult(card.id, label, "conflict", conflicts=({"kind": MISSING_OPERATION,
                            "operation_key": "", "message": str(error)},))
        if card.review_note == note:
            return None, None, result
        return replace(card, review_note=note, version=card.version + 1, updated_at=ctx.now), None, result
    manual_keys = tuple(etk_derive.resolved_operation_key(key, document) for key in card.manual_operation_keys)
    overrides, stale = stale_manual_content(card.document, document, overrides, manual_keys, saved_sketches)
    hard.extend(stale)
    card = replace(card, overrides=overrides, manual_operation_keys=manual_keys)
    soft = [item for item in conflicts if item["kind"] == TEMPLATE_CHANGED]
    versions = (document.get("source") or {}).get("templates") or {}
    new_hash = etk_derive.derived_hash(card.inputs, overrides, ctx.refs.stamp, versions, ctx.builder)
    if hard:
        note: str | None = NOTE_PREFIX + "; ".join(dict.fromkeys(item["message"] for item in hard))
    else:
        note = None if (card.review_note or "").startswith(NOTE_PREFIX) else card.review_note
    changes = etk_derive.document_diff(without_identity(card.document), without_identity(document), norm_loss=norm_loss_db)
    told: tuple[str, ...] = ()
    if card.status is TechcardStatus.ISSUED and _only_new_quiet_warnings(card.document, document, changes):
        # 12.12.2026 (coordinator): a new «нет распиновки» warning alone never issues a revision by itself — no bulk rewrite
        # of issued cards, no ТД set. It shows on the next manual build, «Пересобрать» or issue. The same for an unknown
        # wire name with a similar mark in the cable bases (13.12.2026) — `etk_builder.QUIET_WARNINGS`. A draft is never quiet:
        # it would be issued without the warning. The reason of a crimp norm is not kept back at all (23.12.2026).
        changes = []
        warnings, told = _with_told_reasons(card.document or {}, document)
        if told:
            card = replace(card, document={**(card.document or {}), "warnings": warnings})
    renamed = False
    if rename_reason and not changes and not hard:
        changes = etk_derive.title_diff(without_identity(card.document), without_identity(document))
        renamed = bool(changes)
    status = "conflict" if hard else "unchanged"
    if not changes:
        if new_hash == card.derived_hash and note == card.review_note and not told:
            return None, None, CardResult(card.id, label, status, conflicts=tuple(hard))
        stamped = replace(card, derived_hash=new_hash, review_note=note, version=card.version + 1, updated_at=ctx.now)
        return stamped, None, CardResult(card.id, label, status, conflicts=tuple(hard), told=told)
    # The norms this document brought from БД.ОП become the card's own (in its inputs, with the revision): every later
    # run — the norm pass on or off — starts from them and never brings the stored ones back (review of #1536).
    inputs = accept_norms(card.inputs, document)
    if inputs != card.inputs:
        card = replace(card, inputs=inputs)
        new_hash = etk_derive.derived_hash(card.inputs, overrides, ctx.refs.stamp, versions, ctx.builder)
    if card.status is not TechcardStatus.ISSUED:
        updated = replace(card, document=document, derived_hash=new_hash, review_note=note,
                          version=card.version + 1, updated_at=ctx.now)
        return updated, None, CardResult(card.id, label, "refreshed", tuple(changes), tuple(hard))
    updated = replace(card, document=document, revision=card.revision + 1, derived_hash=new_hash, review_note=note,
                      version=card.version + 1, updated_at=ctx.now)
    reason = f"{rename_reason} ({ctx.now.strftime('%d.%m.%Y')})" if renamed else _journal_reason(ctx, changes, soft)
    revision = TechcardRevision(
        id=uuid4(), project_card_id=card.id, revision=updated.revision, reason=reason,
        actor_name=ACTOR_NAME, occurred_at=ctx.now, document=document, source="auto",
        diff={"changes": changes, "reason": reason})
    return updated, revision, CardResult(
        card.id, label, "revised", tuple(changes), tuple(hard), updated.revision)


def _only_new_quiet_warnings(old: Mapping[str, Any] | None, new: Mapping[str, Any], changes: list[dict[str, str]]) -> bool:
    """The whole difference is the `warnings` list, every added warning is a quiet one (`QUIET_WARNINGS`: the pinout
    one, the unknown wire name, a typed wire Ø, a wire of unknown section) and nothing was removed. A wire warning whose
    text changed but is about the same wire and kind (`quiet_warning_identity`: new similar marks in the base, other
    numbers) is not new; the same missing terminal norms in other words are not new either (`missing_norms`); the pinout
    warning is compared by its whole text, as before."""
    if not changes or any(item["field"] != "Предупреждения сборки" for item in changes):
        return False
    before = [str(item) for item in (old or {}).get("warnings") or []]
    rest = [str(item) for item in new.get("warnings") or []]
    for item in tuple(before):
        if item in rest:
            rest.remove(item)
            before.remove(item)
    lost, loud = missing_norms(before), [item for item in rest if quiet_warning_identity(item) is None]
    changed = bool(lost) and missing_norms(loud) <= lost <= missing_norms(rest)
    if changed:
        before, rest = ([item for item in items if not missing_norms([item])] for items in (before, rest))
    for item in before:
        identity = quiet_warning_identity(item)
        twin = next((other for other in rest if identity is not None and quiet_warning_identity(other) == identity), None)
        if twin is None:
            return False
        rest.remove(twin)
        changed = True
    return (bool(rest) or changed) and all(quiet_warning_identity(item) is not None for item in rest)


def _with_told_reasons(old: Mapping[str, Any], new: Mapping[str, Any]) -> tuple[list[str], tuple[str, ...]]:
    """(the warnings of an issued card with the reasons its fresh build names for the first time, these reasons): why a crimp has
    no norm, or that no base confirms the section its norm stands for (coordinator 23.12.2026). A reason takes the place of
    the same missing norm in its old words. Accepted «как есть», these stay with their acceptance until a revision: it was
    given for them. The other quiet warnings wait for a revision too (12.12.2026)."""
    before, after = ([str(item) for item in document.get("warnings") or []] for document in (old, new))
    unsettled = {normalized_key(item) for item in open_warnings(old)}

    def among(item: str, norms: frozenset[tuple[str, str]]) -> bool:
        own = missing_norms([item])
        return bool(own) and own <= norms
    accepted = missing_norms(item for item in before if item not in after and normalized_key(item) not in unsettled)
    told = tuple(item for item in after if item not in before and tells_of_norm(item) and not among(item, accepted))
    said = missing_norms(told)
    kept = [item for item in before if item not in after and not (normalized_key(item) in unsettled and among(item, said))]
    # In the order of the fresh build: with nothing kept back the two lists are equal, and the next run finds nothing.
    return [*(item for item in after if item in before or item in told), *kept], told


def norm_loss_db(norm: Mapping[str, Any]) -> float | None:
    """The assembly's loss limit, dB, of a coax norm (`coax_vswr.assembly_loss_norm`) — the loss part of the acceptance
    data `document_diff` compares for a card without «Контроль КСВН»; not defined — None."""
    found = assembly_loss_norm(norm)
    return found["lossMaxDb"] if found["status"] == STATUS_OK else None


# ── The run ──

@dataclass
class Report:
    dry_run: bool
    requests: int = 0
    cards: list[CardResult] = field(default_factory=list)
    note: str = ""
    skipped: int = 0
    norms: bool = False
    unchecked_norms: int = 0  # cards whose hand-typed times cannot be told from the reference's: norms not checked
    norm_cap: int = NORMS_MAX_DEFAULT

    def norm_summary(self) -> str:
        """The technologist's notice of a run that brought norms: which norm changed and in how many cards, which cards
        got a revision now, how many wait. '' — no norm was brought."""
        issued = [item for item in self.cards if item.status in ("revised", "refreshed") and _by_norms(item)]
        waiting = [item for item in self.cards if item.status == "deferred"]
        if not issued and not waiting:
            return ""
        cards_by_norm: dict[str, set[str]] = {}
        for item in (*issued, *waiting):
            for change in item.changes:
                if etk_derive.is_norm_change(change):
                    norm = f"{change['label']}: {change['old']} → {change['new']}"
                    cards_by_norm.setdefault(norm, set()).add(item.label)
        lines = [f"Ревизий выпущено: {len(issued)}; ждут следующего запуска: {len(waiting)}.", "Что изменилось:"]
        lines += [f"— {norm} — карт: {len(cards)}" for norm, cards in cards_by_norm.items()]
        if issued:
            lines.append("Выпущены сейчас: " + ", ".join(item.label for item in issued))
        if waiting:
            lines.append("Ждут: " + ", ".join(item.label for item in waiting))
        return "\n".join(lines)

    def count(self, *statuses: str) -> int:
        return sum(1 for item in self.cards if item.status in statuses)

    def text(self) -> str:
        head = "Пробный запуск (ничего не записано)" if self.dry_run else "Обновление ЭТК"
        lines = [f"{head}: запросов {self.requests}, карт {len(self.cards)}"]
        if self.note:
            lines.append(self.note)
        lines += [item.line() for item in self.cards if item.status != "unchanged" or item.conflicts or item.told]
        review = sum(1 for item in self.cards if item.conflicts or item.status == "conflict")
        projects: dict[str, int] = {}
        for item in self.cards:
            if item.status == "revised":
                project = item.label.split(" ", 1)[0] or item.label
                projects[project] = projects.get(project, 0) + 1
        if projects:
            lines.append("По проектам (ревизий): " + ", ".join(f"{name} — {count}" for name, count in sorted(projects.items())))
        if self.norms:
            by_norms = sum(1 for item in self.cards if item.status in ("revised", "refreshed")
                           and any(etk_derive.is_norm_change(change) for change in item.changes))
            lines.append(f"Нормы времени из справочника операций: меняются в {by_norms} картах; не сверялись в выданных "
                         f"(карта собрана до снимка формы генератора или вкладка «Ручная сборка» — время технолога не "
                         f"отличить от справочного) — {self.unchecked_norms}")
            if self.count("deferred"):
                lines.append(f"Ждут следующего запуска (не больше {self.norm_cap} ревизий по нормам за запуск): "
                             f"{self.count('deferred')}")
        else:
            lines.append("Нормы времени из справочника операций не сверялись (ETK_NORM_REFRESH не 1 или --skip-reason norms)")
        told = sum(1 for item in self.cards if item.told and item.status == "unchanged")
        lines.append(
            f"Итого: ревизий {self.count('revised')}, черновиков {self.count('refreshed')}, на проверку технологу "
            f"{review}, " + (f"без ревизии с причиной, названной впервые, {told}, " if told else "")
            + f"без изменений {self.count('unchanged') - told}, пропущено {self.skipped}")
        return "\n".join(lines)


@contextmanager
def single_runner(sessions: sessionmaker[Session]) -> Iterator[bool]:
    """One refresh at a time: a Postgres advisory lock (across the API, the worker and the CLI), a process lock else."""
    bind = sessions.kw.get("bind")
    if bind is not None and bind.dialect.name == "postgresql":
        connection = bind.connect()
        try:
            got = bool(connection.execute(text("SELECT pg_try_advisory_lock(:key)"), {"key": _LOCK_KEY}).scalar())
            try:
                yield got
            finally:
                if got:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _LOCK_KEY})
        finally:
            connection.close()
        return
    if not _PROCESS_LOCK.acquire(blocking=False):
        yield False
        return
    try:
        yield True
    finally:
        _PROCESS_LOCK.release()


def _by_norms(result: CardResult) -> bool:
    return any(etk_derive.is_norm_change(change) for change in result.changes)


def run_refresh(
    sessions: sessionmaker[Session], *, now: datetime | None = None, dry_run: bool = False, everything: bool = False,
    norms: bool | None = None, only_norms: bool = False, norm_cap: int | None = None,
) -> Report:
    """One batch: every pending request, every card with `inputs`. `everything` — check the cards even without
    requests (a deploy with a changed builder). `norms` — bring the БД.ОП time norms (None — `ETK_NORM_REFRESH`);
    `only_norms` — the norm pass alone: only the cards the norms change, every card checked, the requests stay pending."""
    now = now or shop_now()
    norms = norm_refresh_enabled() if norms is None else norms
    norms = norms or only_norms
    everything = everything or only_norms
    report = Report(dry_run=dry_run, norms=norms, norm_cap=norm_refresh_cap() if norm_cap is None else norm_cap)
    with single_runner(sessions) as got:
        if not got:
            report.note = "Другое обновление уже идёт — этот запуск пропущен"
            return report
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            pending = list(uow.session.scalars(select(RefreshRequestRow).where(
                RefreshRequestRow.processed_at.is_(None)).order_by(RefreshRequestRow.created_at)))
            request_ids = [item.id for item in pending]
            reasons = {item.reason for item in pending}
            report.requests = len(pending)
            if not pending and not everything:
                return report
            metadata = uow.operation_cards.metadata()
            templates = tuple(uow.operation_cards.list())
            # Oldest cards first, by a fixed order: the norm cap of a run takes the same cards every time.
            stored = sorted((card for card in uow.techcards.list() if card.inputs), key=lambda card: (card.created_at, str(card.id)))
            card_ids = [card.id for card in stored]
            report.unchecked_norms = sum(1 for card in stored if card.status is TechcardStatus.ISSUED
                                         and not norms_checkable(card.inputs)) if norms else 0
        if metadata is None:
            report.note = "Библиотека операционных карт не загружена — запросы остаются в очереди"
            return report
        refs = load_refs(lambda: SqlAlchemyReferencesUnitOfWork(sessions), norms=norms)
        ctx = Context(
            refs=refs, templates=templates, commit=str(metadata.get("source_commit") or ""),
            snapshot=dict(refs.snapshot) if refs.snapshot is not None else None, builder=etk_derive.builder_hash(),
            reason=REASON_REFERENCE if reasons & {REASON_REFERENCE, REASON_TEMPLATE} else REASON_BUILDER, now=now,
            norms=norms, only_norms=only_norms)
        budget = [report.norm_cap]
        for card_id in card_ids:
            report.cards.append(_refresh_one(sessions, card_id, ctx, dry_run, budget))
        report.skipped = report.count("skipped")
        if not dry_run and (summary := report.norm_summary()):
            _notify_norms(sessions, summary, now)
        if (not dry_run and not only_norms and request_ids and not report.skipped and not report.count("failed")
                and not report.count("deferred")):
            with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
                for row in uow.session.scalars(select(RefreshRequestRow).where(RefreshRequestRow.id.in_(request_ids))):
                    row.processed_at = now
                uow.commit()
    return report


def _notify_norms(sessions: sessionmaker[Session], summary: str, now: datetime) -> None:
    """ONE notice per run to the technologists: what the norm pass of this run did and what waits."""
    with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
        publish_notification(uow.outbox, notification_requested(
            key=f"etk-norms:{now.isoformat()}", now=now, title="ЭТК: нормы времени из справочника операций",
            body=summary, kind="etk_norms", audiences=(TECHNOLOGIST_AUDIENCE,)))
        uow.commit()


def _refresh_one(sessions: sessionmaker[Session], card_id: UUID, ctx: Context, dry_run: bool,
                 budget: list[int] | None = None) -> CardResult:
    try:
        with SqlAlchemyTechcardsUnitOfWork(sessions) as uow:
            card = uow.techcards.get(card_id)
            if card is None or not card.inputs or card.document is None:
                return CardResult(card_id, str(card_id), "unchanged")
            updated, revision, result = evaluate(card, ctx, saved_sketches=tuple(uow.techcards.sketches(card.id)))
            if budget is not None and result.status in ("revised", "refreshed") and _by_norms(result):
                if budget[0] <= 0:  # the run's norm cap is reached: this card waits, nothing written
                    return replace(result, status="deferred", revision=None)
                budget[0] -= 1
            if dry_run:
                return replace(result, revision=None)
            if updated is None:
                return result
            # The version guard: an edit form that saved meanwhile wins (the ORM check covers the rest on PostgreSQL).
            stored = uow.session.scalar(select(ProjectTechcardRow.version).where(ProjectTechcardRow.id == card_id))
            if stored != card.version:
                return CardResult(card_id, result.label, "skipped")
            save_result(uow, updated, revision, result, ctx.now)
            uow.commit()
            return result
    except StaleDataError:
        return CardResult(card_id, str(card_id), "skipped")
    except Exception:  # noqa: BLE001 — one broken card must not stop the batch
        logging.exception("ETK refresh: card %s failed", card_id)
        return CardResult(card_id, str(card_id), "failed")


def save_result(uow: Any, updated: ProjectTechcard, revision: TechcardRevision | None, result: CardResult,
                now: datetime) -> None:
    """Write what `evaluate` decided into an open techcards unit of work: the card, its revision, the automatic ТД
    issue and the journal — of a revision, or of the reasons an issued card got without one. Never commits."""
    uow.techcards.save(updated)
    if result.told:
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_norm_reasons_told",
            actor=Actor(id=uuid4(), name=ACTOR_NAME, department=""), occurred_at=now,
            details={"revision": updated.revision, "reason": f"причина названа впервые: {'; '.join(result.told)}"}))
    if revision is not None:
        uow.techcards.add_revision(revision)
        td_auto.on_revision(uow, updated, revision.reason, now)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_auto_revised",
            actor=Actor(id=uuid4(), name=ACTOR_NAME, department=""), occurred_at=now,
            details={"revision": revision.revision, "reason": revision.reason, "changes": len(result.changes)}))


REISSUE_BUDGET_S = 8.0  # the «В архив» window's check of the issued ETKs; past it the rest is said as not checked


def reissue_preview(record_id: UUID, references_factory: Callable[[], Any], techcards_factory: Callable[[], Any] | None, *,
                    now: datetime | None = None, budget: float | None = None) -> dict[str, Any]:
    """«В архив» / «Вернуть из архива» window (L15b): what the action changes in the issued ETKs, said before it.

    The build reads the record differently after the action only when another record of the same key exists — active or
    itself archived (`resolvable_records`, `records_of_key`; a contact or a lug — in any spelling of its article) — or, a
    return, when the record takes the mark's / article's cells from an active row (`bring_up_to_date_plan`, shown by its own
    quick answer `/return-plan`); neither — `touches` is False and no card is affected, however it finds the record. Then
    every issued card naming the record's key by the same spelling (`reference_usage`; a card the builder leads to it by a
    similar name is not among them — the window says so) is evaluated by the refresh itself (`evaluate`, nothing written) with the bases as they are and as they would be; a
    card is listed when only the second gives a revision. The evaluation stops at `budget` seconds: `checked` of `total`
    cards were evaluated, `more` were not or failed (the window never says «none» for them). `failed` — the cards could
    not be read at all. `review` — the cards that get no revision but the note «нужна проверка
    технолога» (a saved edit would not map). `auto` — automatic revisions are on (ETK_AUTO_REVISION=1): the listed cards
    get their revision by themselves; off — the request waits for a manual run (`python -m app.workflows.etk_refresh`).
    `twin` — the active record the cards move to, "" when the key stays only in the archive. `pull` — a terminal that
    states a pull-off force: leaving or joining the read rows it moves the most frequent value of its maker, which other
    contacts without a norm take (`technology.section_pull_force`); their cards are not among the checked, the window says so."""
    from app.modules.references.application import archived_record_reasons, bring_up_to_date_plan, open_tables, records_of_key
    from app.modules.references.technology import TerminalRecord
    from app.workflows.reference_usage import key_text, record_keys
    with references_factory() as uow:
        open_tables(uow)
        record = uow.tech_operations.get(record_id)
        if record is None:
            raise LookupError("Запись справочника не найдена")
        shelved = set(archived_record_reasons(uow))
        returning = record_id in shelved
        same_key = records_of_key(record, uow)
        twins = [other for other in same_key if other.id not in shelved]
        plan = bring_up_to_date_plan(record, uow, shelved - {record_id}) if returning else ()
    result: dict[str, Any] = {"cards": [], "total": 0, "checked": 0, "more": 0, "twin": key_text(twins[0]) if twins else "",
                              "auto": auto_revision_enabled(), "failed": False, "review": [], "touches": bool(same_key or plan),
                              "pull": False}
    if not same_key and not plan:
        return result  # nothing a card reads changes
    if same_key and record.tab in TERMINAL_TABS:
        # with no active twin the archived rows of the key join or leave the read ones together with it
        moved = [TerminalRecord.from_fields(item.fields) for item in ([record] if twins else [record, *same_key])]
        result["pull"] = any(item.pull_force_min.strip() or item.crimp_height.strip() for item in moved)
    if techcards_factory is None:
        return {**result, "failed": True}
    after = shelved - {record_id} if returning else shelved | {record_id}
    replaced = {record_id: {**record.fields, **{edit.field: edit.value for edit in plan}}} if plan else None
    ids, names = record_keys(record)
    if record.tab in TERMINAL_TABS:  # a card that writes the article as another row of the key does takes this one's norm too
        ids = ids.union(*(record_keys(other)[0] for other in same_key))
    try:
        _count_reissued(result, (ids, names), after, replaced, references_factory, techcards_factory,
                        now or shop_now(), REISSUE_BUDGET_S if budget is None else budget)
    except Exception:  # information only: said on screen, the action stays possible
        logging.exception("«В архив»: the issued ETKs of record %s could not be checked", record_id)
        result["failed"] = True
    return result


def _count_reissued(result: dict[str, Any], keys: tuple[set[str], set[str]], after: set[UUID],
                    replaced: Mapping[UUID, Mapping[str, str]] | None, references_factory: Callable[[], Any],
                    techcards_factory: Callable[[], Any], now: datetime, budget: float) -> None:
    from app.workflows.reference_usage import names_record
    deadline = monotonic() + budget
    with techcards_factory() as uow:
        metadata = uow.operation_cards.metadata()
        templates = tuple(uow.operation_cards.list())
        cards = [card for card in uow.techcards.list() if card.status is TechcardStatus.ISSUED and card.inputs
                 and card.document is not None and names_record((card.document, card.inputs), *keys)]
        sketches = {card.id: tuple(uow.techcards.sketches(card.id)) for card in cards}
    result["total"] = result["more"] = len(cards)
    if metadata is None or not cards or monotonic() > deadline:
        return

    def context(refs: Refs) -> Context:
        return Context(refs=refs, templates=templates, commit=str(metadata.get("source_commit") or ""),
                       snapshot=dict(refs.snapshot) if refs.snapshot is not None else None,
                       builder=etk_derive.builder_hash(), reason=REASON_REFERENCE, now=now)

    as_after = context(load_refs(references_factory, archived=after, replaced=replaced))
    as_is: Context | None = None  # read only when a card would be revised: most answers never need it
    for card in cards:
        if monotonic() > deadline:
            break
        try:
            changed = evaluate(card, as_after, saved_sketches=sketches[card.id])[2]
            listed = changed.status in ("revised", "conflict")
            if listed:
                as_is = as_is or context(load_refs(references_factory))
                before = evaluate(card, as_is, saved_sketches=sketches[card.id])[2]
                listed = before.status != changed.status or before.changes != changed.changes
        except Exception:  # noqa: BLE001 — one broken card stays among the unchecked, the others are told
            logging.exception("«В архив»: card %s could not be evaluated", card.id)
            continue
        result["checked"] += 1
        result["more"] -= 1
        if listed:
            result["cards" if changed.status == "revised" else "review"].append({"card_id": str(card.id), "project": card.project, "item": card.item_index,
                                    "product": card.product_name})


def refresh_tick(sessions: sessionmaker[Session]) -> int:
    """The outbox worker's pass: pending requests become revisions, only with ETK_AUTO_REVISION=1. → revisions made."""
    if not auto_revision_enabled():
        return 0
    report = run_refresh(sessions)
    return report.count("revised", "refreshed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Автоматические ревизии ЭТК по правке справочника или правил сборки")
    parser.add_argument("--dry-run", action="store_true", help="ничего не писать: показать, что изменится")
    parser.add_argument("--all", action="store_true", help="проверить все карты, даже без запросов (после выкладки)")
    reasons = parser.add_mutually_exclusive_group()
    reasons.add_argument("--only-reason", choices=[REASON_NORMS],
                         help="norms — только карты, у которых меняются нормы времени из справочника операций")
    reasons.add_argument("--skip-reason", choices=[REASON_NORMS],
                         help="norms — нормы времени остаются записанными, что бы ни говорил ETK_NORM_REFRESH")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    url = os.getenv("ERP_DATABASE_URL", "").strip()
    if not url:
        print("Задайте ERP_DATABASE_URL (та же база, что у приложения)", file=sys.stderr)
        return 2
    from app.database import build_engine

    engine = build_engine(url)
    try:
        sessions = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
        norms = False if args.skip_reason == REASON_NORMS else None
        print(run_refresh(sessions, dry_run=args.dry_run, everything=args.all, norms=norms,
                          only_norms=args.only_reason == REASON_NORMS).text())
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
