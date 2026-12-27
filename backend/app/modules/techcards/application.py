"""Use cases for persistent project techcards."""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import difflib
import hashlib
import json
import re
from typing import Any, Protocol, Sequence
from uuid import UUID, uuid4

from app.shared.clock import SHOP_TZ, as_utc, shop_moment, shop_wall
from app.shared.events import AuditEvent, OutboxMessage
from app.shared.identity import Actor

from . import card_holds
from .card_holds import Hold
from .project_cards import ProjectTechcard, TechcardRevision, TechcardStatus, TechcardValidationError
from .operation_cards import (
    OperationCardTemplate,
    OperationRecordEdit,
    normalize_record_edit,
    parse_operation_library,
    parse_operation_template,
)
from .etk_builder import EQUIPMENT_ID, EQUIPMENT_TOOLS, NOT_ACCEPTABLE, TEMPLATE_LINE, _route_ops, build_etk
from .etk_wording import END_LETTERS_KEY, card_end_phrases, end_letters, end_letters_of
from .etk_derive import (
    ACCEPTED_KEY, ACCEPTED_LABEL, ORIGIN_SERVER, accepted_warnings, document_diff, equipment_changes, header_time_diff,
    issued_document_changes, newly_accepted, normalized_key, open_warnings, server_warning_keys, title_diff, with_accepted,
)
from .etk_fills import lost_fill
from .etk_live import (
    NOT_FILLED, OPERATIONS_SCREEN, VIEW_KEYS, WITHOUT_TICK, edited_now, filled_alike, first_difference, fresh_card, fresh_operation,
    load_templates, seen_versions, stamp_templates, template_for, template_record, template_version,
)
from .domain.route import RouteError, parse_route, route_json, route_totals
from .domain.pf_split import validate_coax_finishing
from .project_cards import (
    EDITABLE_CARD, EDITABLE_STRIP, hand_edit_letter_warnings,
    json_copy, operation_key, operation_aliases, resolved_operation_key, stale_manual_content,
    with_operation_fingerprints, with_operation_identity, with_review_messages,
)
from .scheme_corrections import EVENT as SCHEME_CORRECTED, scheme_correction
from .template_sheets import TemplateDraftConflict, make_template_id


class TechcardRepository(Protocol):
    def get(self, card_id: UUID) -> ProjectTechcard | None: ...
    def by_key(self, project: str, item_index: str) -> ProjectTechcard | None: ...
    def list(self) -> Sequence[ProjectTechcard]: ...
    def for_project(self, project: str) -> Sequence[ProjectTechcard]: ...
    def save(self, card: ProjectTechcard) -> None: ...
    def add_revision(self, revision: TechcardRevision) -> None: ...
    def revisions(self, card_id: UUID) -> Sequence[TechcardRevision]: ...
    def last_revision(self, card_id: UUID) -> TechcardRevision | None: ...
    def revision_stamps(self, cards: Sequence[ProjectTechcard]) -> dict[UUID, datetime]: ...
    def get_under_project_lock(self, card_id: UUID) -> ProjectTechcard | None: ...
    def own_holds(self, cards: list[ProjectTechcard]) -> dict[UUID, list[Hold]]: ...
    def project_holds(self, project: str) -> list[Hold]: ...
    def delete_card(self, card: ProjectTechcard) -> dict[str, int]: ...


class OperationCardRepository(Protocol):
    def list(self) -> Sequence[OperationCardTemplate]: ...
    def names(self) -> dict[str, str]: ...
    def get(self, source_id: str) -> OperationCardTemplate | None: ...
    def load(self, cards: tuple[OperationCardTemplate, ...], *, imported_at: datetime) -> None: ...
    def edit(self, code: str, edit: OperationRecordEdit, *, changed_at: datetime, changed_by: str,
             over: OperationCardTemplate | None = None) -> int: ...
    def metadata(self) -> dict | None: ...


class AppendOnlyRepository(Protocol):
    def add(self, item) -> None: ...


class UnitOfWork(Protocol):
    techcards: TechcardRepository
    operation_cards: OperationCardRepository
    audit: AppendOnlyRepository
    def __enter__(self): ...
    def __exit__(self, exc_type, exc, traceback): ...
    def commit(self) -> None: ...


@dataclass(frozen=True)
class CreateProjectTechcardCommand:
    project: str
    item_index: str
    product_name: str
    source_calculation: str
    deadline: date | None
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class ChangeProjectTechcardCommand:
    card_id: UUID
    expected_version: int
    actor: Actor
    now: datetime


@dataclass(frozen=True)
class RebuildProjectTechcardCommand(ChangeProjectTechcardCommand):
    document: dict[str, Any]
    # Конфиг генератора как пришёл (до норм справочников); None — входы карты остаются прежними.
    inputs: dict[str, Any] | None = None


@dataclass(frozen=True)
class AutoBuildProjectTechcardCommand(ChangeProjectTechcardCommand):
    config: dict[str, Any]
    technology_source: dict[str, Any] | None = None
    # The raw generator config as received, before `with_technology` fills in the reference norms — stored on the card
    # so it can be derived again; None — the card keeps the inputs it has.
    inputs: dict[str, Any] | None = None
    # «Поправить вручную»: the generator config the manual one was converted from — only to rebuild the automatic
    # scheme the correction is logged against (scheme_corrections.py), never used as a scheme.
    generator_origin: dict[str, Any] | None = None
    # Why the ETK is rebuilt — the revision journal line; a batch rebuild (workflows) names its own reason, and the
    # audit event carries it.
    reason: str = "Автопересборка"
    # The generator's «Выпустить ревизию N» (RD9): an issued card whose rebuilt document does not differ from the issued
    # one (the whole document without service marks, `build_changes`) is left as it is — no revision, no save, no audit —
    # and the revision that does go out carries the changes for «Что изменилось» and is refused while a server-side
    # warning is neither fixed nor accepted. Batch rebuilds (schema upgrades) keep the old behaviour.
    only_if_changed: bool = False
    # The warnings the technologist accepted as they are on «Проверка» ({key, text, reason}); the server stamps who and
    # when (`_stamped_accepted`). None — the card keeps the ones its document has (batch and automatic rebuilds).
    accepted_warnings: tuple[Mapping[str, Any], ...] | None = None
    # May this person write a revision of an issued card (the issue right, «Техкарты проектов» on edit)? A draft build
    # stays under the generator right.
    may_revise: bool = True
    # The next three only for the rebuild command of issued cards (workflows/techcards_rebuild), which checks every card
    # itself; no request schema has them. None — the build and its journal are as without them.
    # What the revision changes, in the shape of `build_changes`: its «Что изменилось». The reason stays the command's.
    changes: tuple[Mapping[str, str], ...] | None = None
    # «Принято как есть» of the revision a rollback returns to, as saved: why, who and when (`_with_restored`).
    restored_warnings: tuple[Mapping[str, Any], ...] | None = None
    # The last check, in the transaction of the build right before the card is saved: what it locks stays locked until the
    # commit, and when it raises nothing is written.
    before_save: Callable[[UnitOfWork], None] | None = None


@dataclass(frozen=True)
class IssueProjectTechcardCommand(ChangeProjectTechcardCommand):
    # «Выпустить ЭТК» (the API and the bulk generation): refused while a server-side warning is neither fixed nor
    # accepted. Off only for a caller that checked `open_warnings` itself.
    refuse_open_warnings: bool = True
    # «Выпустить с N предупреждениями» of the ETK sheet: the warnings accepted with one reason ({key, text, reason}),
    # added to the ones the document has; the server stamps who and when.
    accepted_warnings: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class EditTechcardOperationCommand(ChangeProjectTechcardCommand):
    operation_key: str
    operation: dict[str, Any]
    # «Сохранить также в шаблон»: the edited card goes into the operation's template too (every ETK with this
    # operation shows it), and the operation stays live — it follows its template, not a hand-edited copy.
    to_template: bool = False
    # A caller's revision reason (the setup technician's correction from the machine card, «правка наладчика: …»),
    # else «Правка операции …»; `notice` (technologist's inbox) and `journal` (e.g. the machine's journal line) are
    # written in the same transaction as the revision.
    reason: str = ""
    notice: OutboxMessage | None = None
    journal: tuple[AuditEvent, ...] = ()


@dataclass(frozen=True)
class SaveTechcardRouteCommand(ChangeProjectTechcardCommand):
    """«ПФ» of the ETK by hand: the block scheme (`document.route`) with blocks, their operations in the order of work
    and edges; totals are counted anew."""

    route: dict[str, Any]
    # The split came from the generator's rule (`pf_split`, the move of old ETKs onto ПФ) — stored as «generated»;
    # the revision says why it was made.
    generated: bool = False
    reason: str = "Правка ПФ"


@dataclass(frozen=True)
class EditOperationRecordCommand:
    source_id: str
    record: dict[str, Any]
    actor: Actor
    now: datetime
    # `version` of the card the form was opened on (`card_version`): another edit since then — 409, nothing written.
    base_version: str = ""


def _current(command: ChangeProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    card = uow.techcards.get(command.card_id)
    if card is None:
        raise KeyError(f"Project techcard not found: {command.card_id}")
    if card.version != command.expected_version:
        raise TechcardValidationError(_changed_meanwhile(card, _last_revision(uow, card)))
    return card


def _last_revision(uow: UnitOfWork, card: ProjectTechcard) -> TechcardRevision | None:
    """The header of an issued card's latest revision (no document read); None — a draft, none, or unreadable."""
    if card.status is not TechcardStatus.ISSUED:
        return None
    try:
        return uow.techcards.last_revision(card.id)
    except Exception:  # noqa: BLE001 — the refusal itself must not fail on the journal read
        return None


def _changed_meanwhile(card: ProjectTechcard, last: TechcardRevision | None) -> str:
    """The refusal of a save made on an older version of the card (two people editing one ETK): who changed it and
    what the card is now (shop time), so the second editor knows why and keeps the typed text (the form stays open).
    A draft has no revision journal: its last save time says it (two technologists on one generator draft)."""
    if card.status is TechcardStatus.ISSUED:
        now = f"сейчас ревизия {card.revision}"
    elif card.document is not None:
        now = f"сейчас черновик от {as_utc(card.updated_at).astimezone(SHOP_TZ):%d.%m.%Y %H:%M}"
    else:
        now = "сейчас черновик"
    when = f"{last.issued_local or shop_wall(last.occurred_at):%d.%m.%Y %H:%M}" if last is not None else ""
    who = f" ({last.actor_name}, {when})" if last is not None and last.actor_name else ""
    return (f"ЭТК {card.project} {card.item_index} изменилась после того, как вы открыли форму: {now}{who}. "
            "Ваши правки не сохранены — перенесите их в свежую ЭТК.")


def _revision(card: ProjectTechcard, reason: str, actor: Actor, now: datetime, source: str = "manual",
              changes: Sequence[Mapping[str, Any]] | None = None,
              accepted: Sequence[Mapping[str, Any]] | None = None) -> TechcardRevision:
    """A journal row of the card's current revision. `changes` — what changed ([{operation_key, label, field, old,
    new}], the shape `etk_refresh` writes): stored as `diff` beside the reason, so «Что изменилось» shows it.
    `accepted` — the warnings this revision accepted as they are ({key, text, reason, by, at}): the journal shows them."""
    if card.document is None or card.revision <= 0:
        raise TechcardValidationError("Нельзя записать пустую ревизию ЭТК")
    diff = {
        **({"changes": [dict(item) for item in changes], "reason": reason} if changes else {}),
        **({"accepted": [dict(item) for item in accepted]} if accepted else {}),
    }
    return TechcardRevision(
        id=uuid4(), project_card_id=card.id, revision=card.revision,
        reason=reason, actor_name=actor.name, occurred_at=now,
        document=card.document, source=source,
        diff=diff or None,
    )


def _record_revision(uow: UnitOfWork, card: ProjectTechcard, revision: TechcardRevision) -> None:
    """A new revision of an issued ETK, and the ТД kit follows it in the same unit of work (app/workflows/td_auto.py:
    the first issue on «Выдана», a change on a later revision; never raises)."""
    uow.techcards.add_revision(revision)
    from app.workflows.td_auto import on_revision  # lazy: the workflow reads this module's neighbours

    on_revision(uow, card, revision.reason, revision.occurred_at)


def _with_inputs(card: ProjectTechcard, inputs: dict[str, Any] | None) -> ProjectTechcard:
    return replace(card, inputs=deepcopy(inputs)) if isinstance(inputs, dict) else card


def _with_operation_override(card: ProjectTechcard, key: str, value: dict[str, Any] | None) -> ProjectTechcard:
    """The technologist's hand edit of one operation kept beside the document (`overrides.operations[key]`); None
    takes it out."""
    overrides = dict(card.overrides or {})
    operations = {name: item for name, item in (overrides.get("operations") or {}).items() if name != key}
    if value is not None:
        operations[key] = deepcopy(value)
    if operations:
        overrides["operations"] = operations
    else:
        overrides.pop("operations", None)
    return replace(card, overrides=overrides or None)


def _with_route_override(card: ProjectTechcard, route: dict[str, Any]) -> ProjectTechcard:
    return replace(card, overrides={**(card.overrides or {}), "route": deepcopy(route)})


def _route_override(document: dict[str, Any]) -> dict[str, Any]:
    """The stored manual ПФ route in the override form: blocks name their operations by key (positions do not survive
    a rebuild), the edges stay as they are."""
    route = document.get("route") or {}
    keys = {str(item.get("position")): operation_key(item) for item in document.get("operations") or []}
    return {
        "source": "manual",
        "blocks": [{
            "key": block.get("key"), "name": block.get("name") or "", "final": bool(block.get("final")),
            **({"kit": True} if block.get("kit") else {}),
            "ops": [keys.get(str(position), str(position)) for position in block.get("ops") or []],
        } for block in route.get("blocks") or []],
        "edges": deepcopy(route.get("edges") or []),
    }


def create_project_techcard(command: CreateProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    with uow:
        if uow.techcards.by_key(command.project.strip(), command.item_index.strip()) is not None:
            raise TechcardValidationError("Карточка такого изделия проекта уже существует")
        card = ProjectTechcard.create(
            project=command.project, item_index=command.item_index,
            product_name=command.product_name, source_calculation=command.source_calculation,
            deadline=command.deadline, now=command.now,
        )
        uow.techcards.save(card)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=card.id, event_type="techcards.project_created",
            actor=command.actor, occurred_at=command.now,
            details={"project": card.project, "item_index": card.item_index},
        ))
        uow.commit()
        return card


def _hand_route(document: dict[str, Any], raw: object, generated: bool = False) -> dict[str, Any]:
    """`document.route` from a scheme made by hand: checked against the document's operations (RouteError explains
    what is wrong), operations keep the given order inside a block, totals come from the ETK time rows. `generated` —
    the split is the generator's rule, not a hand edit (source «generated»)."""
    ops, final_name, quantity = _route_ops(document, strict=False)
    if not ops:
        raise RouteError("нет операций")
    route = replace(parse_route(raw, ops, final_name, manual=True), generated=generated)
    if (document.get("build_config") or {}).get("mode") == "coax":
        validate_coax_finishing(route, ops)
    return route_json(route, route_totals(route, {op.position: op.minutes for op in ops}, quantity,
                            unknown_positions={op.position for op in ops if op.unknown_time}))


def _operation_keys(document: dict[str, Any] | None) -> list[str] | None:
    try:
        return [operation_key(item) for item in (document or {}).get("operations") or []]
    except (AttributeError, TechcardValidationError):
        return None


def _keep_hand_route(previous: dict[str, Any] | None, document: dict[str, Any]) -> dict[str, Any]:
    """A rebuild keeps the ПФ the technologist cut by hand (`document.route`, source manual) while the operations are
    the same ones in the same places and the new build brings no hand-made scheme of its own (`build_config.route`).
    A split by the generator's rule (source generated — an old ETK moved onto ПФ) is kept the same way while the new
    build has no split of its own (derived); a new generated split replaces it. A scheme the generator drew in the
    config (`build_config.route` with source «generated», «Сложная сборка») is a generated one too: the hand-cut ПФ
    win over it."""
    aliases = operation_aliases(previous, document)
    if aliases:
        document = {**document, "operation_key_aliases": aliases}
    old = (previous or {}).get("route")
    new = document.get("route") if isinstance(document, dict) else None
    old_source = old.get("source") if isinstance(old, dict) else None
    new_source = new.get("source") if isinstance(new, dict) else None
    if old_source not in ("manual", "generated") or new_source == "manual" or (old_source == "generated" and new_source == "generated"):
        return document
    keys = _operation_keys(previous)
    if not keys:
        if old_source == "manual":
            raise TechcardValidationError("Ручная схема ПФ не сопоставлена с операциями — требуется проверка технолога")
        return document
    try:
        positions = {key: position for position, key in enumerate(_operation_keys(document) or [], start=1)}
        mapped = deepcopy(old)
        for block in mapped["blocks"]:
            block["ops"] = [positions[resolved_operation_key(keys[position - 1], document)] for position in block["ops"]]
        return {**document, "route": _hand_route(document, mapped, generated=old_source == "generated")}
    except (RouteError, AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        if old_source == "manual":
            raise TechcardValidationError(f"Ручная схема ПФ не подошла: {error}") from error
        return document


def _validate_saved_sketches(uow: UnitOfWork, card: ProjectTechcard) -> None:
    sketches = getattr(uow.techcards, "sketches", lambda _card_id: ())(card.id)
    keys = [resolved_operation_key(sketch.operation_key, card.document or {}) for sketch in sketches]
    if None in keys or len(keys) != len(set(keys)):
        raise TechcardValidationError("Эскиз не сопоставлен с операцией — требуется проверка технолога перед пересборкой")


def _with_size_check(uow: UnitOfWork, previous: dict[str, Any] | None, card: ProjectTechcard) -> ProjectTechcard:
    """A rebuild keeps the hand edits and sketches; one saved for other assembly sizes (the cable length changed in the
    config) is flagged in the card's review note — «Длина изменилась — проверьте инструкцию» — instead of passing as
    still valid. The sizes each piece was saved for stay in the overrides until it is saved again."""
    listed = getattr(uow.techcards, "sketches", None)
    sketches = listed(card.id) if listed is not None else None
    overrides, stale = stale_manual_content(previous, card.document or {}, card.overrides, card.manual_operation_keys,
                                            sketches)
    return replace(card, overrides=overrides,
                   review_note=with_review_messages(card.review_note, [item["message"] for item in stale]))


@dataclass(frozen=True)
class SketchChange:
    """A sketch picture of one ETK operation uploaded, replaced or removed: `before` / `after` — the file names ('' —
    none). The caller passes it only when the picture really changed (other bytes, or a removal of an existing one)."""

    operation_key: str
    before: str
    after: str
    actor: Actor


def _sketch_reason(card: ProjectTechcard, change: SketchChange) -> tuple[str, list[dict[str, Any]]]:
    operation = next((item for item in (card.document or {}).get("operations") or []
                      if _same_key(item, change.operation_key)), {"code": "", "position": ""})
    label = operation_label(operation)
    verb = "убран" if not change.after else "заменён" if change.before else "добавлен"
    reason = f"Эскиз {verb}: {label[0].lower()}{label[1:]}"
    after = f"{change.after} (новая картинка)" if change.after and change.after == change.before else change.after
    return reason, [{"operation_key": change.operation_key, "label": label, "field": "Эскиз",
                     "old": change.before, "new": after}]


def _same_key(operation: Mapping[str, Any], key: str) -> bool:
    try:
        return operation_key(dict(operation)) == key
    except TechcardValidationError:
        return False


def recheck_sketch_sizes(uow: UnitOfWork, card: ProjectTechcard, now: datetime,
                         change: SketchChange | None = None) -> ProjectTechcard:
    """After a sketch upload or removal (in the same unit of work): a sketch uploaded again is checked on the current
    document, a removed one loses its size record — the review note says so at once. Only `overrides` and
    `review_note` change, under the usual version bump; nothing to change — nothing is saved, the version stays.
    `change` on an issued ETK: what fitters see changed, so the card gets revision N+1 with the journal line «Эскиз
    заменён: операция 5 «…»» and the file names old → new (the ТД kit follows, as for any revision)."""
    checked = _with_size_check(uow, card.document, card)
    issued_change = change is not None and card.status is TechcardStatus.ISSUED and bool(change.before or change.after)
    if checked.overrides == card.overrides and checked.review_note == card.review_note and not issued_change:
        return card
    updated = replace(card, overrides=checked.overrides, review_note=checked.review_note,
                      revision=card.revision + 1 if issued_change else card.revision,
                      version=card.version + 1, updated_at=now)
    uow.techcards.save(updated)
    if issued_change and change is not None:
        reason, changes = _sketch_reason(updated, change)
        _record_revision(uow, updated, _revision(updated, reason, change.actor, now, changes=changes))
    return updated


def rebuild_project_techcard(command: RebuildProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    with uow:
        current = _current(command, uow)
        document = command.document
        if isinstance(document, dict):
            document = dict(document)
            if current.inputs:
                # The server derives this card itself (`etk_derive`): its warnings are the server's, a client cannot
                # send them away. A hand-built document (no inputs) brings its own `warnings`.
                document["warnings"] = list((current.document or {}).get("warnings") or [])
            # A raw document never brings its own «who and when» of accepted warnings: the server stamps them, and
            # keeps only those whose warning the document still has.
            raw = document.get(ACCEPTED_KEY)
            accepted = stamped_accepted(raw if isinstance(raw, list) else None, current.document, command.actor, command.now)
        updated = _with_inputs(current.rebuild(_keep_hand_route(current.document, document), command.now), command.inputs)
        if isinstance(document, dict):
            updated = _with_acceptances(updated, accepted)
            if current.status is TechcardStatus.ISSUED:
                # A revision of an issued card by this route follows the rule of «Выпустить ЭТК».
                _refuse_open_warnings(updated.document)
        _validate_saved_sketches(uow, updated)
        updated = _with_size_check(uow, current.document, updated)
        uow.techcards.save(updated)
        if updated.revision > current.revision:
            _record_revision(uow, updated, _revision(updated, "Пересборка", command.actor, command.now))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_rebuilt",
            actor=command.actor, occurred_at=command.now,
            details={"revision": updated.revision},
        ))
        uow.commit()
        return updated


def _stamped_accepted(command: AutoBuildProjectTechcardCommand, previous: Mapping[str, Any] | None) -> list[dict[str, str]]:
    return stamped_accepted(command.accepted_warnings, previous, command.actor, command.now)


def stamped_accepted(entries: Sequence[Mapping[str, Any]] | None, previous: Mapping[str, Any] | None,
                     actor: Actor, now: datetime) -> list[dict[str, str]]:
    """The accepted warnings the built document carries: the request's ({key, text, reason}), each stamped by the
    server — who (the principal) and when (its clock), never the client's; one accepted before with the same reason
    keeps its stamp. None — the current document's are kept as they are. A reason is mandatory."""
    before = {normalized_key(item["key"]): item for item in accepted_warnings(previous)}
    if entries is None:
        return list(before.values())
    stamped: dict[str, dict[str, str]] = {}
    for raw in entries:
        if not isinstance(raw, Mapping):
            continue
        key = normalized_key(raw.get("key"))
        text = normalized_key(raw.get("text")) or key
        reason = normalized_key(raw.get("reason"))
        if not key or key in stamped:
            continue
        if not reason:
            raise TechcardValidationError(f"Не указана причина, почему принято как есть: {text}")
        old = before.get(key)
        kept = old is not None and old["reason"] == reason and old["by"] and old["at"]
        stamped[key] = {"key": key, "text": text, "reason": reason,
                        "by": old["by"] if kept else actor.name,
                        "at": old["at"] if kept else now.isoformat(timespec="minutes"),
                        # Where it came from stays known: a stale «server» acceptance sent again is dropped.
                        **({"origin": old["origin"]} if old is not None and old.get("origin") else {})}
    return list(stamped.values())


def _with_restored(document: dict[str, Any], restored: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The built document with `restored_warnings` as they were saved — never stamped anew, never dropped: one whose
    warning this document does not have of its own, or that somebody has accepted since, refuses the build."""
    kept = document.get(ACCEPTED_KEY) or []
    free = server_warning_keys(document) - {normalized_key(item.get("key")) for item in kept}
    lost = [key for item in restored if (key := normalized_key(item.get("key"))) not in free or item.get("origin") != ORIGIN_SERVER]
    if lost:
        raise TechcardValidationError(f"Принятое предупреждение не вернуть таким, каким было: {'; '.join(lost)}")
    return with_accepted(document, [*kept, *restored])


def _with_acceptances(card: ProjectTechcard, accepted: Sequence[Mapping[str, Any]],
                      restored: Sequence[Mapping[str, Any]] = ()) -> ProjectTechcard:
    """The rebuilt card with its «принято как есть»: only the ones whose warning it still has (or the screen still shows). Asked of
    the REBUILT card, not of the build: `ProjectTechcard.rebuild` adds the warnings of the kept hand edits, and their acceptance would
    be dropped as one without a warning (`etk_derive.derive` applies them last too)."""
    document = with_accepted(card.document or {}, accepted)
    return replace(card, document=_with_restored(document, restored) if restored else document)


def _auto_built(
    command: AutoBuildProjectTechcardCommand, uow: UnitOfWork, current: ProjectTechcard,
) -> tuple[ProjectTechcard, dict[str, Any]]:
    """The card as «Создать» leaves it (config → ETK by the operation library, the hand-cut ПФ kept), not saved."""
    library = uow.operation_cards.list()
    if not library:
        raise TechcardValidationError("Библиотека операционных карт не загружена")
    try:
        document = stamp_templates(build_etk(
            command.config, library, technology_source=command.technology_source,
        ), library)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    updated = _with_inputs(current.rebuild(_keep_hand_route(current.document, document), command.now), command.inputs)
    updated = _with_acceptances(updated, _stamped_accepted(command, current.document), command.restored_warnings or ())
    _validate_saved_sketches(uow, updated)
    return _with_size_check(uow, current.document, updated), document


def build_changes(previous: dict[str, Any] | None, document: dict[str, Any] | None) -> list[dict[str, str]]:
    """What «Выпустить ревизию N» of the generator changes in an issued ETK ([{operation_key, label, field, old, new}]):
    the whole document without its service marks (`etk_derive.issued_document_changes`). The automatic revisions keep
    their narrower `document_diff`."""
    return issued_document_changes(previous, document)


def _changed_what(changes: Sequence[Mapping[str, Any]]) -> str:
    """«Опрессовка терминалов А1 — Вход, Контроль ОТК и ещё 2»: what a generator revision changed, for the journal
    line; an accepted warning — «Принято как есть: <предупреждение>»."""
    def name(item: Mapping[str, Any]) -> str:
        label, field = str(item.get("label") or "").strip(), str(item.get("field") or "").strip()
        if label == ACCEPTED_LABEL:
            return f"{label}: {field}"
        return f"{label} — {field}" if label and field and label != field else field or label
    names = list(dict.fromkeys(name(item) for item in changes))
    return ", ".join(names[:3]) + (f" и ещё {len(names) - 3}" if len(names) > 3 else "")


def _without_mark(text: str) -> str:
    """A not-acceptable warning without its service mark: «…, заведите карточку операции (принятием не снимается)» →
    «…, заведите карточку операции»."""
    return re.sub(r"\s*\(?" + re.escape(NOT_ACCEPTABLE) + r"\)?\s*$", "", text).strip()


def _refuse_open_warnings(document: Mapping[str, Any] | None) -> None:
    """An ETK is never issued with a server-side warning that was neither fixed nor accepted (coordinator, 10.12.2026)."""
    # A generator screen check is stored as the form wrote it («• «Провод …» … вне диапазона …»): shown without the marker.
    left = [text.lstrip("•·- ").strip() for text in open_warnings(document)]
    # «Принятием не снимается» (оплётки без способа, операция без карточки — L07): причина их не закрывает, сказать прямо.
    hard = [_without_mark(text) for text in left if NOT_ACCEPTABLE in text]
    if hard:
        listed = "; ".join(hard[:3]) + (f" и ещё {len(hard) - 3}" if len(hard) > 3 else "")
        raise TechcardValidationError(
            f"ЭТК не выпущена: {listed}. Принять как есть нельзя — исправьте в генераторе и сохраните ЭТК заново."
        )
    if left:
        listed = "; ".join(left[:3]) + (f" и ещё {len(left) - 3}" if len(left) > 3 else "")
        raise TechcardValidationError(
            f"ЭТК не выпущена: предупреждения сборки не исправлены и не приняты — {listed}. "
            "Исправьте их или примите как есть с причиной на шаге «Проверка» генератора."
        )


def preview_project_techcard_changes(
    command: AutoBuildProjectTechcardCommand, uow: UnitOfWork,
) -> tuple[ProjectTechcard, list[dict[str, str]] | None]:
    """«Схема полуфабрикатов» and «Проверка» of the generator: the card the build would make from this config, computed
    in a unit of work that is never committed — no save, no revision, no ТД kit, no audit event (the form may hold an
    older version of the card: the preview is still shown, the build checks the version). For an issued card also what
    «Выпустить ревизию N» would change (empty — nothing: no revision); a draft — None (its save is not a revision)."""
    with uow:
        current = uow.techcards.get(command.card_id)
        if current is None:
            raise KeyError(f"Project techcard not found: {command.card_id}")
        updated, _ = _auto_built(command, uow, current)
        if current.status is not TechcardStatus.ISSUED:
            return updated, None
        return updated, build_changes(current.document, updated.document)


# Who may write a revision of an issued ETK from the generator: the same right as «Выпустить ЭТК» (/issue).
REVISE_DENIED = "Ревизию выданной ЭТК выпускает сотрудник с правом выпуска ЭТК (раздел «Техкарты проектов» на правку)."


def auto_build_project_techcard(command: AutoBuildProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    with uow:
        current = _current(command, uow)
        if current.status is TechcardStatus.ISSUED and not command.may_revise:
            raise PermissionError(REVISE_DENIED)
        updated, document = _auto_built(command, uow, current)
        changes: list[dict[str, str]] | None = None
        if command.only_if_changed and current.status is TechcardStatus.ISSUED:
            changes = build_changes(current.document, updated.document)
            if not changes:
                return current  # nothing to issue: the issued revision stays, nothing is written
            _refuse_open_warnings(updated.document)
        if command.before_save is not None:
            command.before_save(uow)
        uow.techcards.save(updated)
        revised = updated.revision > current.revision
        if revised:
            reason = f"{command.reason}: {_changed_what(changes)}" if changes else command.reason
            _record_revision(uow, updated, _revision(updated, reason, command.actor, command.now, changes=changes or command.changes,
                                                     accepted=newly_accepted(current.document, updated.document)))
        # The generator's reason is a revision's reason: a draft save does not carry it.
        with_reason = command.reason != "Автопересборка" and (revised or not command.only_if_changed)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_auto_built",
            actor=command.actor, occurred_at=command.now,
            details={
                "revision": updated.revision,
                "operations": len(document["operations"]),
                "warnings": len(document["warnings"]),
                **({"reason": command.reason} if with_reason else {}),
            },
        ))
        correction = scheme_correction(document, command.generator_origin, current.document)
        if correction is not None:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=updated.id, event_type=SCHEME_CORRECTED,
                actor=command.actor, occurred_at=command.now,
                details={
                    "project": updated.project, "item_index": updated.item_index, "card_id": str(updated.id),
                    "revision": updated.revision,
                    **correction,
                },
            ))
        uow.commit()
        return updated


def issue_project_techcard(command: ChangeProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    """«Выпустить ЭТК»: revision 1. Refused (`IssueProjectTechcardCommand.refuse_open_warnings`, the API and the batch
    generation) while a server-side warning is neither fixed nor accepted; the warnings accepted with the issue
    (`accepted_warnings`, the sheet's window) are stamped and stored first. Acceptances whose warning is gone are
    dropped."""
    with uow:
        current = _current(command, uow)
        if isinstance(current.document, dict):
            entries = [*accepted_warnings(current.document), *getattr(command, "accepted_warnings", ())]
            accepted = stamped_accepted(entries, current.document, command.actor, command.now)
            current = replace(current, document=with_accepted(current.document, accepted))
        if getattr(command, "refuse_open_warnings", False):
            _refuse_open_warnings(current.document)
        updated = current.issue(command.now)
        uow.techcards.save(updated)
        _record_revision(uow, updated, _revision(updated, "Первая выдача", command.actor, command.now,
                                                 accepted=accepted_warnings(updated.document)))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_issued",
            actor=command.actor, occurred_at=command.now,
            details={"revision": updated.revision},
        ))
        uow.commit()
        return updated


def _edited_operation(operation: dict[str, Any], actor: Actor, now: datetime, *, stamp: bool = True) -> dict[str, Any]:
    """SUPPLYMAP TcBuild.gs etkApplyOpEdit_: the operation's card (steps, tooling, safety, defects) goes through the
    same normalization as a library record; the operation is stamped as edited (at, by) — not when the edit goes into
    the template too (`stamp` False: the operation stays live). The card name stays; the view-only keys of the read
    (`card_source`…) are not stored."""
    operation = {key: value for key, value in operation.items() if key not in VIEW_KEYS and (stamp or key != "edited")}
    card = operation.get("card")
    if not isinstance(card, dict):
        raise TechcardValidationError(
            f"У операции {operation.get('position') or operation.get('code') or ''} нет карточки — "
            "сначала заведи её в «Шаблонах техкарт»"
        )
    try:
        record = normalize_record_edit({**card, "name": str(card.get("name") or operation.get("code") or "")})
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    return {
        **operation,
        "card": {
            **card,
            "safety": record.safety, "defects": record.defects,
            "steps": [{**step.__dict__, "tolerance": "" if step.tolerance == "-" else step.tolerance} for step in record.steps],
            "tooling": [tool.__dict__ for tool in record.tooling],
        },
        **({"edited": _edit_mark(actor, now)} if stamp else {}),
    }


def _edit_mark(actor: Actor, now: datetime) -> dict[str, str]:
    # «Правлена»: момент с поясом («2026-12-22T14:05+01:00»). Прежние штампы — текст «дд.мм.гггг чч:мм» по часам
    # прежнего пояса — остаются как записаны (документ под контролем не переписывается); читаются оба вида.
    return {"at": shop_moment(now).isoformat(timespec="minutes"), "by": actor.name}


def operation_label(operation: Mapping[str, Any]) -> str:
    """«Операция 3 «Обжим контактов» — X4»: the operation in Russian as the ETK shows it — its number, the generator's
    title (else the card name) without a «CODE | » prefix, the connector unless it is a bare positional number. The
    code is never part of it (it stays in `operation_key` of the journal's changes)."""
    position = str(operation.get("position") or "").strip()
    card = operation.get("card") if isinstance(operation.get("card"), Mapping) else {}
    title = str(operation.get("title") or card.get("name") or "").strip()
    title = title.split(" | ", 1)[-1].strip() if " | " in title else title
    connector = str(operation.get("connector") or "").strip()
    named = f"Операция {position}".strip() if position else "Операция"
    if title:
        named += f" «{title}»"
    if connector and not connector.split(" · ")[-1].isdigit() and connector not in title:
        named += f" — {connector}"
    return named


def _edit_reason(operation: Mapping[str, Any]) -> str:
    """The journal line of a hand edit: «Правка: операция 3 «Резка»» (the reason names the operation in Russian; what
    changed is in the revision's `diff`)."""
    label = operation_label(operation)
    return f"Правка: {label[0].lower()}{label[1:]}"


# ── What a hand edit changed: the effective content of one operation, compared after normalization ──

_SPACES = re.compile(r"[ \t\u00a0]+")
_DECIMAL_COMMA = re.compile(r"(?<=\d),(?=\d)")
_NUMBER = re.compile(r"[+-]?\d+(?:\.\d+)?")
STRIP_FIELDS = (("a", "lenA", "Зачистка начала (сторона А), мм"), ("b", "lenB", "Зачистка конца (сторона В), мм"))
STEP_KINDS = {"Операция": "Шаг", "Контроль": "Контроль"}


def _canon(value: object) -> str:
    """A text as compared: line ends, runs of spaces and the edges of every line do not count, nor does a decimal
    comma against a point («0,5» = «0.5»). Everything else does: a tolerance or a size is an engineering quantity read
    as written — «1,5» ≠ «1,50», «3» ≠ «+3»."""
    text = "" if value is None else str(value)
    lines = [_SPACES.sub(" ", line).strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return _DECIMAL_COMMA.sub(".", "\n".join(lines).strip())


def _canon_value(value: object) -> str:
    """A quantity compared by value — a tool's consumption norm, a ПФ link's count per item: «0,50» = «0.5»."""
    text = _canon(value)
    if _NUMBER.fullmatch(text):
        try:
            return format(Decimal(text).normalize(), "f")
        except InvalidOperation:
            return text
    return text


def _canon_tree(value: object) -> object:
    """A JSON value as compared: texts by `_canon`, numbers by value, mappings regardless of key order."""
    if isinstance(value, Mapping):
        return {str(key): _canon_tree(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_canon_tree(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    return _canon_value(value)


def _stored(value: object) -> str:
    """A text as the ETK stores it, for the journal: only the edges trimmed (never the comparison's normal form)."""
    return "" if value is None else str(value).strip()


def _shown(value: str) -> str:
    return value.replace(".", ",") if _NUMBER.fullmatch(value) else value


def _card_of(operation: Mapping[str, Any]) -> Mapping[str, Any]:
    card = operation.get("card")
    return card if isinstance(card, Mapping) else {}


def _step_lines(operation: Mapping[str, Any]) -> list[tuple[tuple[str, str, str], tuple[str, str, str]]]:
    """The steps that count: (compared, as stored) — kind, text, tolerance («-» = none)."""
    steps = []
    for step in _card_of(operation).get("steps") or []:
        if not isinstance(step, Mapping) or not _canon(step.get("text")):
            continue
        kind = str(step.get("kind") or "Операция").strip()
        tolerance = "" if _canon(step.get("tolerance")) == "-" else _stored(step.get("tolerance"))
        steps.append(((kind, _canon(step.get("text")), _canon(tolerance)), (kind, _stored(step.get("text")), tolerance)))
    return steps


def _step_text(step: tuple[str, str, str]) -> str:
    kind, text, tolerance = step
    prefix = "Контроль: " if kind == "Контроль" else ""
    return f"{prefix}{text}" + (f" (допуск: {tolerance})" if tolerance else "")


def _tool_lines(operation: Mapping[str, Any]) -> dict[str, list[tuple[tuple[str, ...], str]]]:
    """Tooling by section, in its order inside the section (the numbering is per section, so the order of the sections
    in the list does not count): (compared, the line as stored)."""
    sections: dict[str, list[tuple[tuple[str, ...], str]]] = {}
    for tool in _card_of(operation).get("tooling") or []:
        if not isinstance(tool, Mapping) or not _canon(tool.get("name")):
            continue
        key: list[str] = [_canon(tool.get("name")), _canon(tool.get("inventory_number"))]
        parts = [_stored(tool.get("name"))]
        if _canon(tool.get("inventory_number")):
            parts.append(f"инв. № {_stored(tool.get('inventory_number'))}")
        for name in ("program", "parameters"):
            compared = _canon(tool.get(name))
            key.append("" if compared == "-" else compared)
            if compared and compared != "-":
                parts.append(_stored(tool.get(name)))
        key += [_canon_value(tool.get("norm")), _canon(tool.get("unit"))]
        if _canon(tool.get("norm")):
            parts.append(" ".join(part for part in (_stored(tool.get("norm")), _stored(tool.get("unit"))) if part))
        sections.setdefault(str(tool.get("section") or "Инструмент").strip(), []).append((tuple(key), " · ".join(parts)))
    return sections


def _strip_values(operation: Mapping[str, Any]) -> dict[str, str]:
    fields = operation.get("fields") if isinstance(operation.get("fields"), Mapping) else {}
    strip = fields.get("strip") if isinstance(fields.get("strip"), Mapping) else {}
    return {key: _stored(strip.get(key)) for _, key, _ in STRIP_FIELDS}


def operation_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What a hand edit changed in one operation, for the revision journal: [{operation_key, label, field, old, new}]
    with the field in Russian (the shape `etk_refresh` writes). Compared is what an edit can change and fitters read —
    the card (safety, tooling by section, steps with their kind and tolerance, defects) and the strip sizes — texts by
    `_canon` (a tolerance and a strip size as written), a tool's norm by value; empty rows do not count. `old` / `new`
    are the texts as stored (edges trimmed), never the compared form. Nothing effective — []."""
    key = operation_key(dict(after))
    label = operation_label(after)
    changes: list[dict[str, Any]] = []

    def add(field: str, old: object, new: object) -> None:
        changes.append({"operation_key": key, "label": label, "field": field, "old": old, "new": new})

    old_card, new_card = _card_of(before), _card_of(after)
    if _canon(old_card.get("safety")) != _canon(new_card.get("safety")):
        add("Требование безопасности", _stored(old_card.get("safety")), _stored(new_card.get("safety")))
    old_tools, new_tools = _tool_lines(before), _tool_lines(after)
    for section in dict.fromkeys([*old_tools, *new_tools]):
        old_rows, new_rows = old_tools.get(section, []), new_tools.get(section, [])
        if [row for row, _ in old_rows] != [row for row, _ in new_rows]:
            add(section, [line for _, line in old_rows], [line for _, line in new_rows])
    old_steps, new_steps = _step_lines(before), _step_lines(after)
    matcher = difflib.SequenceMatcher(a=[step for step, _ in old_steps], b=[step for step, _ in new_steps], autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        # A replaced run pairs step for step; what is left over is removed or added.
        paired = min(i2 - i1, j2 - j1) if tag == "replace" else 0
        for offset in range(paired):
            (old, old_text), (new, new_text) = old_steps[i1 + offset], new_steps[j1 + offset]
            number = j1 + offset + 1
            if old[0] != new[0]:
                add(f"Шаг {number}: тип", STEP_KINDS.get(old[0], old[0]), STEP_KINDS.get(new[0], new[0]))
            if old[1] != new[1]:
                add(f"Шаг {number}", old_text[1], new_text[1])
            if old[2] != new[2]:
                add(f"Шаг {number}: допуск", old_text[2], new_text[2])
        for index in range(i1 + paired, i2):
            add(f"Шаг {index + 1} убран", _step_text(old_steps[index][1]), "")
        for index in range(j1 + paired, j2):
            add(f"Шаг {index + 1} добавлен", "", _step_text(new_steps[index][1]))
    if _canon(old_card.get("defects")) != _canon(new_card.get("defects")):
        add("Типовые дефекты", _stored(old_card.get("defects")), _stored(new_card.get("defects")))
    old_strip, new_strip = _strip_values(before), _strip_values(after)
    for _, name, field in STRIP_FIELDS:
        if _canon(old_strip[name]) != _canon(new_strip[name]):
            add(field, _shown(old_strip[name]), _shown(new_strip[name]))
    return changes


def discard_project_techcard_draft(command: ChangeProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    with uow:
        updated = _current(command, uow).discard_draft(command.now)
        uow.techcards.save(updated)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.project_draft_discarded",
            actor=command.actor, occurred_at=command.now, details={},
        ))
        uow.commit()
        return updated


def holds_for_cards(
    uow: UnitOfWork, cards: list[ProjectTechcard], now: datetime,
) -> dict[UUID, tuple[list[Hold], list[str]]]:
    """Per card: (why it cannot be deleted, old drafts that would go with it). Its own state, its children, the
    neighbour modules that point at it and the generator / assembly drafts of its КБ touched in the last 24 hours —
    a fixed number of statements for all the cards, so the list can ask for a whole page at once."""
    own = uow.techcards.own_holds(cards)
    session = getattr(uow, "session", None)
    neighbours: dict[UUID, list[Hold]] = {}
    drafts: dict[UUID, tuple[list[Hold], list[str]]] = {}
    if session is not None:
        from app.workflows.techcard_holds import bulk_draft_state, bulk_neighbour_holds  # lazy: reads the neighbours' tables

        neighbours = bulk_neighbour_holds(session, cards)
        drafts = bulk_draft_state(session, cards, now)
    result: dict[UUID, tuple[list[Hold], list[str]]] = {}
    for card in cards:
        holds: list[Hold] = []
        if card.status is TechcardStatus.ISSUED or card.issued_at is not None or card.revision > 0:
            holds.append(card_holds.ISSUED)
        if card.document is not None:
            holds.append(card_holds.HAS_ETK)
        fresh, old = drafts.get(card.id, ([], []))
        holds += [*own[card.id], *neighbours.get(card.id, []), *fresh]
        result[card.id] = (holds, old)
    return result


def _card_holds(uow: UnitOfWork, card: ProjectTechcard, now: datetime) -> tuple[list[Hold], list[str]]:
    return holds_for_cards(uow, [card], now)[card.id]


def _lost_with_card(card: ProjectTechcard) -> list[str]:
    """What the card itself carries that goes with it (a card without a document keeps only these)."""
    lost: list[str] = []
    if card.inputs:
        lost.append("ввод генератора")
    if card.overrides:
        lost.append("правки операций")
    if card.manual_operation_keys:
        lost.append("ручные операции")
    if card.review_note:
        lost.append("заметка проверки")
    if card.deadline:
        lost.append(f"срок {card.deadline.strftime('%d.%m.%Y')}")
    return lost


def preview_project_techcard_delete(card_id: UUID, now: datetime, uow: UnitOfWork) -> dict[str, Any]:
    """What «Удалить карточку ТК» would do now, for its confirm window: the refusals, what is lost with the card and the
    old drafts that go with it. Informational — `delete_project_techcard` decides again under the lock."""
    with uow:
        card = uow.techcards.get(card_id)
        if card is None:
            raise KeyError(f"Project techcard not found: {card_id}")
        holds, old = _card_holds(uow, card, now)
        return {"holds": [hold.text for hold in holds], "steps": [hold.step for hold in holds if hold.step],
                "lost": _lost_with_card(card), "drafts": old}


def delete_project_techcard(command: ChangeProjectTechcardCommand, uow: UnitOfWork) -> ProjectTechcard:
    """«Удалить карточку ТК»: only a card nothing rests on. One transaction, in this order: the project lock (the same
    one the writers that create a holder take), the card and its holders read under it, the version-guarded delete."""
    with uow:
        current = uow.techcards.get_under_project_lock(command.card_id)
        if current is None:
            raise KeyError(f"Project techcard not found: {command.card_id}")
        if current.version != command.expected_version:
            raise TechcardValidationError(_changed_meanwhile(current, _last_revision(uow, current)))
        holds, old_drafts = _card_holds(uow, current, command.now)
        if holds:
            raise TechcardValidationError(
                f"Карточку ТК {current.project} · {current.item_index} удалить нельзя: " + "; ".join(hold.text for hold in holds))
        removed = uow.techcards.delete_card(current)
        old = {
            "id": str(current.id), "project": current.project, "item_index": current.item_index,
            "product_name": current.product_name, "source_calculation": current.source_calculation,
            "deadline": current.deadline.isoformat() if current.deadline else None, "status": current.status.value,
            "version": current.version, "revision": current.revision, "review_note": current.review_note,
            "manual_operation_keys": list(current.manual_operation_keys), "derived_hash": current.derived_hash,
            "issued_at": current.issued_at.isoformat() if current.issued_at else None,
            "issued_local": current.issued_local.isoformat() if current.issued_local else None,
            "inputs": current.inputs, "overrides": current.overrides,
            "created_at": current.created_at.isoformat(), "updated_at": current.updated_at.isoformat(),
        }
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=current.id, event_type="techcards.project_card_deleted",
            actor=command.actor, occurred_at=command.now,
            details={"project": current.project, "item_index": current.item_index,
                     "черновики генератора": str(removed["generator_drafts"]),
                     "черновики сборки": str(removed["assembly_drafts"]),
                     "ушли черновики": "; ".join(old_drafts),
                     "было": json.dumps(old, ensure_ascii=False, default=str)},
        ))
        uow.commit()
        return current


def _hand_override(current: ProjectTechcard, key: str) -> Mapping[str, Any] | None:
    """The kept hand edit of an operation (`overrides.operations`), None — it follows its template."""
    edits = (current.overrides or {}).get("operations") if isinstance(current.overrides, Mapping) else None
    edit = edits.get(key) if isinstance(edits, Mapping) else None
    return edit if isinstance(edit, Mapping) else None


def _card_from(current: ProjectTechcard, stored: Mapping[str, Any], templates: Sequence[OperationCardTemplate],
               template: OperationCardTemplate, filled: Callable[[], Mapping[str, Any] | None]) -> str:
    """The version of the template the stored card of an operation was filled from (`etk_live.template_version`), "" — not
    known. A hand-edited one — what its edit was made over (`card_template_version`, kept since 22.12.2026), or the template
    as it is now when the card reads as that fills it: nothing newer can be overwritten. Another — the document's stamp; it goes stale (a save into the template keeps it, so does an automatic refresh that changes nothing), so
    a card a refresh would not revise — it reads as the template fills it now, or differs in what never makes a revision —
    is a card of the template as it is now."""
    now = template_version(template)
    key = operation_key(dict(stored))
    if _hand_edited(current, key):
        version = str((_hand_override(current, key) or {}).get("card_template_version") or "")
        return now if version != now and filled_alike(stored.get("card"), filled()) else version
    version = seen_versions(current.document, templates, current.updated_at).get(str(stored.get("template_id") or "").strip()) or ""
    if version == now:
        return now
    card = filled()
    if card is None:
        return version
    same = filled_alike(stored.get("card"), card) or not document_diff(
        {"operations": [dict(stored)]}, {"operations": [{**stored, "card": {name: value for name, value in card.items() if name != TEMPLATE_LINE}}]})
    return now if same else version


def _operation_template(current: ProjectTechcard, stored: Mapping[str, Any],
                        uow: UnitOfWork) -> tuple[list[OperationCardTemplate], OperationCardTemplate | None]:
    templates = load_templates(uow.operation_cards, [current.document])
    return templates, template_for(stored, {item.source_id: item for item in templates}, templates)


# The two ways out for a hand edit whose template went on without it.
_HAND_WAYS = (f"Измените операцию в разделе {OPERATIONS_SCREEN} или верните её к шаблону кнопкой «Вернуть операцию к шаблону» на "
              "листе операции (ручная правка этой карты пропадёт)")


def _template_changed(template: OperationCardTemplate, *, hand: bool = False) -> TechcardValidationError:
    who = f", {template.changed_by}" if template.changed_by else ""
    when = f" ({shop_moment(template.changed_at):%d.%m.%Y}{who})" if template.changed_at else ""
    filled = "по прежнему тексту заполнили и правили эту карту" if hand else "по нему заполнили эту карту"
    what_next = _HAND_WAYS if hand else "Откройте операцию заново после обновления карты"
    return TechcardValidationError(
        f"Шаблон операции {template.code} изменили{when} после того, как {filled}. Правка в шаблон не "
        f"пойдёт: она затёрла бы новый текст. {what_next}; {WITHOUT_TICK}")


def _strip_corrected(operation: Mapping[str, Any], built: Mapping[str, Any]) -> str:
    """The strip size the setup technician corrected, as the refusal names it; "" — the sizes are the built ones."""
    ours, theirs = ((((item.get("fields") or {}) if isinstance(item.get("fields"), Mapping) else {}).get("strip") or {}) for item in (operation, built))
    for name, side in (("lenA", "A"), ("lenB", "B")):
        now, own = (_stored(sizes.get(name)) if isinstance(sizes, Mapping) else "" for sizes in (ours, theirs))
        if _canon(now) != _canon(own):
            letters = end_letters_of(built)
            end = "А" if side == "A" else "Б" if letters else "В"
            return f"Длина зачистки конца {end} ({now or 'не задана'}) исправлена в этой карте, по сборке — {own or 'не задана'}"
    return ""


def _refused_before_edit(current: ProjectTechcard, operation: Mapping[str, Any], stored: Mapping[str, Any],
                         templates: Sequence[OperationCardTemplate], template: OperationCardTemplate,
                         built: Mapping[str, Any] | None) -> TechcardValidationError | None:
    """Why «Сохранить также в шаблон» is refused whatever the technologist types into the card, None — it depends on that."""
    if built is None:
        return TechcardValidationError(NOT_FILLED)
    hand = _hand_edited(current, operation_key(dict(operation)))
    version = _card_from(current, stored, templates, template, lambda: built["card"])
    if not version:
        return TechcardValidationError(f"Неизвестно, по какому шаблону операции {template.code} заполнена эта карта. " + (
            f"Её правили вручную раньше, чем это стали запоминать. {_HAND_WAYS}" if hand
            else "Откройте операцию заново после обновления карты") + f"; {WITHOUT_TICK}")
    if version != template_version(template):
        return _template_changed(template, hand=hand)
    if strip := _strip_corrected(operation, built):
        return TechcardValidationError(f"{strip}: после записи в шаблон карта заполнится заново, и исправление пропадёт. Верните "
                                       f"длину как по сборке; {WITHOUT_TICK}")
    return None


def template_refusals(current: ProjectTechcard, uow: UnitOfWork) -> dict[str, str]:
    """{operation key: why «Сохранить также в шаблон» would be refused before anything is typed} — of the hand-edited
    operations of an issued card: the screen shows the reason in place of the tick. An operation that follows its template
    is not asked about (it reads as the template but for the hours before a refresh; the save itself still answers)."""
    if current.status is not TechcardStatus.ISSUED or not isinstance(current.document, Mapping):
        return {}
    keys = [key for item in current.document.get("operations") or [] if isinstance(item, Mapping) and isinstance(item.get("card"), Mapping)
            and (key := _key_or_empty(item)) and _hand_edited(current, key)]
    if not keys:
        return {}
    templates = load_templates(uow.operation_cards, [current.document])
    by_id = {item.source_id: item for item in templates}
    found = {}
    for key in keys:
        stored = next(item for item in current.document["operations"] if _same_key(item, key))
        template = template_for(stored, by_id, templates)
        if template is not None and (refused := _refused_before_edit(
                current, stored, stored, templates, template, fresh_operation(current.document, key, templates))):
            found[key] = str(refused).removesuffix(f"; {WITHOUT_TICK}") + "."  # there is no tick beside it to take off
    return found


def _key_or_empty(operation: Mapping[str, Any]) -> str:
    try:
        return operation_key(dict(operation))
    except TechcardValidationError:
        return ""


def operation_template_edit(
    current: ProjectTechcard, operation: Mapping[str, Any], templates: Sequence[OperationCardTemplate],
) -> tuple[OperationCardTemplate, OperationRecordEdit]:
    """What «Сохранить также в шаблон» writes: (the template, its new record) for `operation` — the operation of the card
    with the technologist's edit. TechcardValidationError — it cannot go into the template, with the reason (nothing of it is
    a write: the rehearsal counts the refusals by this function, `workflows.etk_tick_probe`).

    The rule is «identical or refuse» (`etk_live.template_record`), and its proof: the card filled from the new template must
    read exactly as the technologist left it — else a line he added or moved would be undone by the next refresh."""
    document, key = current.document or {}, operation_key(dict(operation))
    stored = next(item for item in document.get("operations") or [] if _same_key(item, key))
    template = template_for(stored, {item.source_id: item for item in templates}, templates)
    if template is None:
        raise TechcardValidationError("У операции нет шаблона в библиотеке — сохранить правку в шаблон нельзя")
    built = fresh_operation(document, key, templates)
    filled = built["card"] if built is not None else {}
    hand = _hand_edited(current, key)
    if refused := _refused_before_edit(current, operation, stored, templates, template, built):
        raise refused
    letters = end_letters_of(document.get("build_config"))
    seen = None if hand or filled_alike(stored.get("card"), filled) else stored.get("card")
    try:
        edited = edited_now(operation["card"], seen, filled)
        edit = normalize_record_edit(template_record(template, filled, edited, letters=letters, kind=str(operation.get("type") or "")))
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    after = template.with_edit(edit, changed_at=current.updated_at, changed_by="")
    if lost := lost_fill(template, after, str(operation.get("type") or "")):
        raise TechcardValidationError(
            f"По словам, которые вы изменили, сборщик находит, куда поставить значение изделия ({lost}): без них оно пропало бы в картах "
            f"других изделий. Измените операцию в разделе {OPERATIONS_SCREEN}; {WITHOUT_TICK}")
    refilled = fresh_card(document, key, [after if item.source_id == template.source_id else item for item in templates])
    if place := first_difference(edited, refilled):
        raise TechcardValidationError(
            f"{place}: карта, заполненная по такому шаблону, читалась бы не так, как вы её оставили, — правка пропала бы при "
            f"обновлении карты. Измените операцию в разделе {OPERATIONS_SCREEN}; {WITHOUT_TICK}")
    return template, edit


def _card_to_template(
    current: ProjectTechcard, command: EditTechcardOperationCommand, operation: Mapping[str, Any], uow: UnitOfWork,
) -> tuple[dict[str, Any], str, list[OperationCardTemplate]]:
    """«Сохранить также в шаблон»: the edited card written into the operation's template (one template per operation
    code, as «Шаблоны техкарт» saves it), in the same unit of work (`operation_template_edit` — what goes there and what is
    refused); a record the template already holds is not written again (no template change, no journal line). Returns the
    ETK document stamped with the template versions its cards were filled from before the edit, so every other operation of
    this template is filled anew from the edited template on read, the version of the template now and the templates as they are now."""
    document = current.document or {}
    templates = load_templates(uow.operation_cards, [document])
    template, edit = operation_template_edit(current, operation, templates)
    saved = template
    if (edit.safety, edit.defects, tuple(edit.steps), tuple(edit.tooling)) != (
            template.safety, template.defects, tuple(template.steps), tuple(template.tooling)):
        if not uow.operation_cards.edit(template.code, edit, changed_at=command.now, changed_by=command.actor.name, over=template):
            # Another save came first: what this card was filled from is no longer the template.
            raise _template_changed(replace(template, changed_at=None), hand=_hand_edited(current, command.operation_key))
        saved = template.with_edit(edit, changed_at=command.now, changed_by=command.actor.name)
        uow.audit.add(AuditEvent(
            id=uuid4(),
            aggregate_id=UUID("00000000-0000-0000-0000-000000000018"),
            event_type="techcards.operation_record_edited",
            actor=command.actor,
            occurred_at=command.now,
            details={"code": template.code, "steps": str(len(edit.steps)), "tooling": str(len(edit.tooling)),
                     "from_etk": f"{current.project} {current.item_index}"},
        ))
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    return {**document, "source": {**source, "templates": seen_versions(document, templates, current.updated_at)}}, template_version(saved), [
        saved if item.source_id == template.source_id else item for item in templates]


def _stored_op(card: ProjectTechcard, key: str) -> dict[str, Any] | None:
    document = with_operation_fingerprints(card.document) or {}
    return next((item for item in document.get("operations") or [] if operation_key(item) == key), None)


def applied_edit(stored: Mapping[str, Any], sent: Mapping[str, Any]) -> dict[str, Any]:
    """The operation to store: the STORED one with only the editable parts taken from what the client sent (the card's
    safety, defects, steps, tooling — or the whole card where none was stored; the strip lengths). Whatever else came back with it — the screen's ГРН and kit
    request on the parts (`attach_parts`), housings, coax connector fields, view labels — is never stored."""
    result = json_copy(dict(stored))
    sent_card = sent.get("card")
    if isinstance(sent_card, Mapping):
        if not isinstance(result.get("card"), dict):
            # An operation stored without a card gets the one sent (under its name), as a library record would.
            result["card"] = {"name": sent_card.get("name")}
        result["card"].update({name: json_copy(sent_card[name]) for name in EDITABLE_CARD if name in sent_card})
    sent_fields = sent.get("fields") if isinstance(sent.get("fields"), Mapping) else {}
    sent_strip = sent_fields.get("strip")
    fields = result.get("fields")
    if isinstance(sent_strip, Mapping) and isinstance(fields, dict) and isinstance(fields.get("strip"), dict):
        fields["strip"].update({name: sent_strip[name] for name in EDITABLE_STRIP if name in sent_strip})
    return result


# A word that tells one machine from another inside its description: «MHF-4», «1.37», «5,5» — not «малый».
_VARIANT = re.compile(r"[\w.,+/-]*[a-z0-9][\w.,+/-]*")


def _machine_text(tool: Mapping[str, Any]) -> tuple[str, str]:
    """(the line's full name, its inventory number), for comparing."""
    name, number = (" ".join(str(tool.get(key) or "").split()).casefold() for key in ("name", "inventory_number"))
    return name, number.replace(" ", "")


def _same_name(left: str, right: str) -> bool:
    """Two full names of one machine: the same article («SR-16M» before « | », the whole name where there is no bar) and, in the
    description after it, the same variant — «SR-IPEX | … MHF-4» and «SR-IPEX | … MHF-1» are two presses."""
    (article, _, rest), (other, _, described) = left.partition(" | "), right.partition(" | ")
    return article.strip() == other.strip() and sorted(_VARIANT.findall(rest)) == sorted(_VARIANT.findall(described))


def _same_machine(line: Mapping[str, Any], stored: Mapping[str, Any], known: Sequence[Mapping[str, Any]]) -> bool:
    """The edited tooling line still names the machine of the stored one: the same number (or the number erased) and the same machine by
    name, none other known by the new name. Another number — also another unit of the same base number — is another machine: under one
    base number БД.ОБ holds different ones (ОБ.006.1 SR-16M, ОБ.006.2 KS-4C), and a wrong link outweighs the right number."""
    (name, number), (old_name, old_number) = _machine_text(line), _machine_text(stored)
    link = str(stored.get(EQUIPMENT_ID) or "").strip()
    return (number == old_number or not number) and _same_name(name, old_name) and (
        name == old_name or not any(_machine_text(tool)[0] == name and str(tool[EQUIPMENT_ID]).strip() != link for tool in known))


def _known_model(line: Mapping[str, Any], known: Sequence[Mapping[str, Any]]) -> str:
    """The equipment model this ETK knows for a newly written machine: by its exact number AND its name — the full one, else the
    machine by it (`_same_name`) — or by the name alone where the line has no number; several models or none — ""."""
    name, number = _machine_text(line)
    named = [(_machine_text(tool)[0], str(tool[EQUIPMENT_ID]).strip()) for tool in known if not number or _machine_text(tool)[1] == number]
    models = {link for text, link in named if text == name} or {link for text, link in named if _same_name(text, name)}
    return next(iter(models)) if len(models) == 1 else ""


def _known_machines(document: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """The machines this ETK knows by their equipment model: the lines of its cards and the ones linked in its config (a template lists
    the machine that was not chosen, too)."""
    document = document or {}
    config = document.get("build_config") if isinstance(document.get("build_config"), Mapping) else {}
    lines = [tool for op in document.get("operations") or [] if isinstance(op, Mapping) and isinstance(op.get("card"), Mapping)
             for tool in op["card"].get("tooling") or [] if isinstance(tool, Mapping)]
    for op in config.get("ops") or []:
        for tool in (op.get(EQUIPMENT_TOOLS) if isinstance(op, Mapping) else None) or []:
            if isinstance(tool, Mapping):
                lines += [{**tool, "name": tool.get("name"), "inventory_number": tool.get("inventory")},
                          {**tool, "name": tool.get("tool")}]
    return [dict(line) for line in lines if str(line.get(EQUIPMENT_ID) or "").strip()]


def _with_equipment_links(edited: dict[str, Any], stored: Mapping[str, Any], document: Mapping[str, Any] | None) -> dict[str, Any]:
    """The edited operation with the equipment model (`equipment_model_id`) of its tooling lines: neither the edit form nor the
    normalization of a record carries it, while the grouped cutting and the resource board tell the machine by it. A line that still
    names its machine (`_same_machine`), wherever it was moved, keeps the link; the line of another machine takes the link this ETK
    knows for that one (`_known_model`), else none: its new number says the machine, as for any line without a link. A line the
    technologist did not touch and that had no link stays without. A link sent by the client is not read."""
    card = edited.get("card")
    before = (stored.get("card") or {}).get("tooling") if isinstance(stored.get("card"), Mapping) else None
    if not isinstance(card, Mapping) or not any(isinstance(tool, Mapping) and str(tool.get(EQUIPMENT_ID) or "").strip() for tool in before or []):
        return edited
    left = [tool for tool in before or [] if isinstance(tool, Mapping)]
    lines = [{key: value for key, value in tool.items() if key != EQUIPMENT_ID} for tool in card.get("tooling") or []]
    links: dict[int, str] = {}
    known = _known_machines(document)
    for same in (lambda line, tool: _machine_text(line) == _machine_text(tool), lambda line, tool: _same_machine(line, tool, known)):
        for index, line in enumerate(lines):
            found = next((place for place, tool in enumerate(left) if same(line, tool)), None) if index not in links else None
            if found is not None:
                links[index] = str(left.pop(found).get(EQUIPMENT_ID) or "").strip()
    for index, line in enumerate(lines):
        if index not in links and line.get("section") == "Оборудование":
            links[index] = _known_model(line, known)
    return {**edited, "card": {**card, "tooling": [{**line, EQUIPMENT_ID: links[index]} if links.get(index) else line
                                                   for index, line in enumerate(lines)]}}


def _stored_operation(current: ProjectTechcard, key: str, actor: Actor) -> dict[str, Any] | None:
    """The operation as stored, normalized the way an edit of it is (`_edited_operation`); None — not found or no
    card."""
    stored = _stored_op(current, key)
    if stored is None or not isinstance(stored.get("card"), dict):
        return None
    try:
        return _edited_operation(dict(stored), actor, current.updated_at, stamp=False)
    except TechcardValidationError:
        return None


def _hand_edited(card: ProjectTechcard, key: str) -> bool:
    if key in card.manual_operation_keys:
        return True
    return any(_same_key(item, key) and item.get("edited") for item in (card.document or {}).get("operations") or [])


def _already_saved(card: ProjectTechcard, command: EditTechcardOperationCommand,
                   last: TechcardRevision | None) -> bool:
    """A retry of an edit whose answer was lost: the card's current revision is this person's edit of this operation
    and the operation already holds exactly what is sent — the save is done, not refused."""
    if (last is None or card.status is not TechcardStatus.ISSUED or last.revision != card.revision
            or last.source != "manual" or last.actor_name != command.actor.name):
        return False
    touched = {str(item.get("operation_key") or "") for item in ((last.diff or {}).get("changes") or [])
               if isinstance(item, Mapping)}
    if touched != {command.operation_key} and not (command.to_template and _already_returned(
            card, command.operation_key, command.actor, command.expected_version, last)):
        return False
    stored = _stored_op(card, command.operation_key)
    before = _stored_operation(card, command.operation_key, command.actor)
    if stored is None or before is None:
        return False
    try:
        sent = _lettered(card.document, _edited_operation(applied_edit(stored, command.operation), command.actor, command.now,
                                                          stamp=False))
    except TechcardValidationError:
        return False
    return operation_changes(before, sent) == []


# Said in the revision line when a hand edit of a keyed card typed «В» in an end phrase (`_lettered`).
RELETTERED = "буква второго конца записана как «Б» (карта с буквами концов А/Б)"


def _lettered(document: Mapping[str, Any] | None, operation: dict[str, Any]) -> dict[str, Any]:
    """A hand edit of a card with the letters А/Б (`build_config.endLetters`): its texts name the second end «Б» as the build
    does — «конец В» typed by habit reads «конец Б» (the closed list of `etk_wording.end_phrases`) — and it carries the
    key, also when it was kept from before the card moved to the new letters. Other cards — as typed."""
    letters = end_letters_of((document or {}).get("build_config") if isinstance(document, Mapping) else None)
    if not letters:
        return operation
    operation = {**operation, END_LETTERS_KEY: letters}  # the sheet names the ends by it: texts and sizes in one letter
    if not isinstance(operation.get("card"), dict):
        return operation
    with end_letters(letters):
        return {**operation, "card": card_end_phrases(deepcopy(operation["card"]))}


def _edited_over(current: ProjectTechcard, stored: Mapping[str, Any], uow: UnitOfWork) -> str:
    """The template version the hand edit is made over — a later «Сохранить также в шаблон» of it compares with this. An
    edit of a hand edit keeps the first one's: its texts still come from there."""
    templates, template = _operation_template(current, stored, uow)
    if template is None:
        return ""
    return _card_from(current, stored, templates, template, lambda: fresh_card(current.document, operation_key(dict(stored)), templates))


def edit_project_operation(command: EditTechcardOperationCommand, uow: UnitOfWork) -> ProjectTechcard:
    """«Править операцию» of an issued ETK (also the strip sizes of the setup technician): a real change is exactly one
    new revision whose journal line names the operation and whose `diff` lists every field old → new; a save that
    changes nothing effective (`operation_changes` is empty: same texts after normalization, empty rows dropped) writes
    nothing to the ETK — no revision, no override, no ТД change, no notice — and returns the card as it is (same
    version: the screen says «Изменений нет»). Only the editable parts of the sent operation are applied to the stored
    one (`applied_edit`). «Сохранить также в шаблон» with nothing changed in the operation updates only the template
    (its own journal); the operation stays where it was (a hand edit stays one: its mark lives in the revisioned
    document) — unless the whole operation is now what the builder gives (`_same_whole`): then there is nothing to keep
    apart, and it goes back to its template. The same rule when the text of a hand edit was changed too: with an older name,
    time or machine it stays a hand edit. Those are returned only by «Вернуть операцию к шаблону», whose window names them. A retry of a save already stored (lost answer) returns that revision."""
    with uow:
        current = uow.techcards.get(command.card_id)
        if current is None:
            raise KeyError(f"Project techcard not found: {command.card_id}")
        if current.version != command.expected_version:
            last = _last_revision(uow, current)
            if _already_saved(current, command, last):
                return current
            raise TechcardValidationError(_changed_meanwhile(current, last))
        stored = _stored_op(current, command.operation_key) if current.status is TechcardStatus.ISSUED else None
        if stored is None:
            # The domain's refusal: not built, not issued, or no such operation.
            current.edit_operation(command.operation_key, dict(command.operation), command.now)
            raise TechcardValidationError("Операция ЭТК не найдена")
        typed = _edited_operation(applied_edit(stored, command.operation), command.actor, command.now,
                                  stamp=not command.to_template)
        typed = _with_equipment_links(typed, stored, current.document)
        operation = _lettered(current.document, typed)
        relettered = operation.get("card") != typed.get("card")
        hand = _hand_edited(current, command.operation_key)
        updated = current.edit_operation(command.operation_key, operation, command.now, live=command.to_template)
        operation = next(item for item in updated.document["operations"] if operation_key(item) == command.operation_key)
        before = _stored_operation(current, command.operation_key, command.actor)
        changes = operation_changes(before, operation) if before is not None else None
        if changes == []:
            if command.to_template and hand:
                # The hand edit as it is goes into the template. By the template as written now: the same whole — the operation
                # follows it again (a revision; decided here, in the first request, so a repeat after a lost answer finds it
                # done); anything else differs — the ETK does not change, no revision, the same version (the screen reads it so),
                # and the kept edit is one of the template as saved now.
                _, version, templates = _card_to_template(current, command, operation, uow)
                if _same_whole(stored, _as_template_fills(current, stored, templates)[0]):
                    return _returned_to_template(current, stored, templates, command, uow)
                if override := _hand_override(current, command.operation_key):
                    uow.techcards.save(_with_operation_override(current, command.operation_key, {
                        **override, "base_template_version": version, "card_template_version": version}))
                uow.commit()
            return current
        source, version, live = None, "", command.to_template
        if command.to_template:
            stamped, version, templates = _card_to_template(current, command, operation, uow)
            source = stamped["source"]
            if hand:
                fresh = _as_template_fills(current, operation, templates)[0]
                live = _same_whole(operation, fresh)
                if live:  # what comes back with the builder's operation beside the new text: the link to the machine
                    changes = [*(changes or []), *_return_changes(operation, fresh)]
                operation = fresh if live else {**operation, "edited": _edit_mark(command.actor, command.now)}
                updated = current.edit_operation(command.operation_key, operation, command.now, live=live)
                operation = next(item for item in updated.document["operations"] if operation_key(item) == command.operation_key)
        # The edit rides along with the inputs; an edit that went into the template too follows the template again.
        updated = _with_operation_override(updated, command.operation_key, None if live else {
            "operation": operation,
            # An edit that went into the template and stays a hand edit is one of the template as just written.
            "base_template_version": version or (((current.document or {}).get("source") or {}).get("templates") or {}).get(
                str(stored.get("template_id") or "").strip(), ""),
            "card_template_version": version or _edited_over(current, stored, uow),
        })
        # The technologist has just checked this operation: its size flag leaves the review note.
        updated = _without_settled_warnings(current, _with_size_check(uow, current.document, updated), command.operation_key)
        reason = command.reason or _edit_reason(operation)
        if relettered:
            reason = f"{reason} — {RELETTERED}"
        if source is not None:
            updated = replace(updated, document={**updated.document, "source": source})
            reason = f"{reason} — и в шаблон"
        uow.techcards.save(updated)
        if updated.revision > current.revision:
            _record_revision(uow, updated, _revision(updated, reason, command.actor, command.now, changes=changes))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.operation_edited",
            actor=command.actor, occurred_at=command.now,
            details={"operation_key": command.operation_key, "revision": updated.revision,
                     **({"to_template": True} if command.to_template else {})},
        ))
        for event in command.journal:
            uow.audit.add(event)
        if command.notice is not None:
            uow.outbox.add(command.notice)
        uow.commit()
        return updated


@dataclass(frozen=True)
class ReturnOperationToTemplateCommand(ChangeProjectTechcardCommand):
    operation_key: str
    seen: str  # `operation_return_preview`: what the person confirmed


def _as_template_fills(current: ProjectTechcard, stored: Mapping[str, Any],
                       templates: Sequence[OperationCardTemplate]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """(the hand-edited operation as the builder gives it now, what that changes in this ETK — the texts and sizes of the hand
    edit that go, and what else the operation missed meanwhile). The number, the ends and the key stay."""
    key = operation_key(dict(stored))
    if not _hand_edited(current, key):
        raise TechcardValidationError("Операцию в этой ЭТК вручную не правили — она уже идёт по шаблону. Обновите страницу")
    fresh = fresh_operation(current.document, key, templates, traced=False)
    if fresh is None:
        raise TechcardValidationError("Сборщик не заполняет карту этой операции по шаблону (нет шаблона, нет данных сборки или операция в них "
                                      "другая) — вернуть её к шаблону нельзя. Пересоберите ЭТК в генераторе")
    fresh = _with_kept_links(with_operation_identity(fresh, stored), stored)
    return fresh, _return_changes(stored, fresh)


def _with_kept_links(fresh: dict[str, Any], stored: Mapping[str, Any]) -> dict[str, Any]:
    """The builder's operation with the link of a line it gives without one, when the stored operation has that very line linked: the
    builder links a template's line by the text it was linked under (`etk_builder._linked_tool`), and a line reworded on the way
    into the template is not known to it yet."""
    known = {_machine_text(tool): str(tool[EQUIPMENT_ID]).strip() for tool in _card_of(stored).get("tooling") or []
             if isinstance(tool, Mapping) and str(tool.get(EQUIPMENT_ID) or "").strip()}
    tooling = [{**tool, EQUIPMENT_ID: known[_machine_text(tool)]} if isinstance(tool, Mapping) and not str(tool.get(EQUIPMENT_ID) or "").strip()
               and _machine_text(tool) in known else tool for tool in fresh["card"].get("tooling") or []]
    return {**fresh, "card": {**fresh["card"], "tooling": tooling}}


# What the generator sets in a strip beside the lengths a hand edit may change.
_STRIP_BUILT = (("a", "Разделка (сторона А)"), ("b", "Разделка (сторона В)"),
                ("coreA", "Жила, у коаксиала — диэлектрик (сторона А), мм"), ("coreB", "Жила, у коаксиала — диэлектрик (сторона В), мм"),
                ("braidA", "Оплётка (сторона А), мм"), ("braidB", "Оплётка (сторона В), мм"))
# Marks of an operation, not its content.
_NOT_CONTENT = ("card", "title", "edited", "operation_fingerprint", *VIEW_KEYS)
# {a part of an operation: how its line in the list of changes begins}.
_NAMED_PARTS = {"result": ("Результат",), "connector": ("Подпись операции",), "semis": ("Принимает",), "components": ("Комплектующие",),
                "time": ("Норма времени",), "times": ("Норма времени",), "fields": ("Параметры операции", "Заглубление контакта", "Норма КСВН")}
_END_B_LABEL = re.compile(r"((?:сторон[аыу]|конц?[аеу]?|длина) )В(?!\w)")


def _strip_text(value: object) -> str:
    return ("есть" if value else "нет") if isinstance(value, bool) else _shown(_canon(value))


def _return_changes(stored: Mapping[str, Any], fresh: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Everything that differs between the hand-edited operation and the one the builder gives: the texts and strip lengths of the
    edit, then what it kept from an older build — the name, the machine, the times, the parameters, the parts. A difference
    none of these lines names is said too: an empty list means the operation is the same."""
    changes = operation_changes(stored, fresh)
    old, new = {"operations": [dict(stored)]}, {"operations": [dict(fresh)]}
    changes += title_diff(old, new) + [{**item, "field": "Станок"} for item in equipment_changes(old, new)]
    # The parts listed so far set equal.
    kept = {**stored, "card": fresh["card"]}
    before, after = ((item.get("fields") or {}).get("strip") for item in (stored, fresh))
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        changes += [{"field": field, "old": _strip_text(before.get(name)), "new": _strip_text(after.get(name))} for name, field in _STRIP_BUILT
                    if _strip_text(before.get(name)) != _strip_text(after.get(name))]
        listed = (*EDITABLE_STRIP, *(name for name, _ in _STRIP_BUILT))
        same = {name: after[name] if name in listed else value for name, value in before.items() if name not in listed or name in after}
        kept["fields"] = {**stored["fields"], "strip": {**same, **{name: after[name] for name in after if name in listed}}}
    rest = document_diff({"operations": [kept]}, new) + header_time_diff(kept, fresh)
    said = [str(item["field"]) for item in rest]

    def named(part: str) -> bool:
        return any(field.startswith(begin) for field in said for begin in _NAMED_PARTS.get(part, ()))
    cards = [{name: value for name, value in (item.get("card") or {}).items() if name not in (*EDITABLE_CARD, "name")} for item in (stored, fresh)]
    if cards[0] != cards[1] or any(kept.get(part) != fresh.get(part) and not named(part) for part in dict.fromkeys([*kept, *fresh]) if part not in _NOT_CONTENT):
        rest.append({"field": "Данные сборщика", "old": "как при прежней сборке", "new": "по нынешним правилам"})
    key, label = operation_key(dict(fresh)), operation_label(fresh)
    letter = "Б" if end_letters_of(fresh) else None
    return [{"operation_key": key, "label": label, "field": _END_B_LABEL.sub(rf"\g<1>{letter}", str(item["field"])) if letter else item["field"],
             "old": item["old"], "new": item["new"]} for item in changes + rest]


def _same_whole(stored: Mapping[str, Any], fresh: Mapping[str, Any]) -> bool:
    """Nothing but the edit mark sets the hand-edited operation apart from the one the builder gives. The link of a tooling line to its
    equipment model is an identity, not content (as for `etk_refresh`, `without_identity`): the edit kept it, lost it before 23.12.2026 or
    took another line's — either way it comes from the builder's line when the operation goes back."""
    def unlinked(operation: Mapping[str, Any]) -> dict[str, Any]:
        card = operation["card"]
        return {**operation, "card": {**card, "tooling": [{key: value for key, value in tool.items() if key != EQUIPMENT_ID} for tool in card.get("tooling") or []]}}
    return not _return_changes(unlinked(stored), unlinked(fresh))


def _return_mark(fresh: Mapping[str, Any]) -> str:
    """What the confirmation window showed: the return writes exactly this operation or refuses."""
    return hashlib.sha1(json.dumps(fresh, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _return_reason(operation: Mapping[str, Any]) -> str:
    label = operation_label(operation)
    return f"Возвращена к шаблону: {label[0].lower()}{label[1:]}"


def _already_returned(card: ProjectTechcard, key: str, actor: Actor, expected_version: int, last: TechcardRevision | None) -> bool:
    """A repeated return whose answer was lost: the very next version of the card is this person's return of this operation."""
    stored = _stored_op(card, key) if card.status is TechcardStatus.ISSUED else None
    return (stored is not None and last is not None and not _hand_edited(card, key) and card.version == expected_version + 1
            and (last.revision, last.source, last.actor_name) == (card.revision, "manual", actor.name)
            and last.reason == _return_reason(stored))


def _without_settled_warnings(before: ProjectTechcard, after: ProjectTechcard, key: str) -> ProjectTechcard:
    """The build's warnings without «в тексте ручной правки осталась буква конца «В»» of an operation whose texts say it no more —
    corrected, or filled by the builder anew — and without its «принято как есть»: when the letter comes back the warning is
    open again (`valid_accepted`). Nothing of it — the card as it is."""
    said, still = (hand_edit_letter_warnings(operations, [index for index, item in enumerate(operations) if _same_key(item, key)])
                   for card in (before, after) for operations in [(card.document or {}).get("operations") or []])
    warnings = (after.document or {}).get("warnings")
    if not isinstance(warnings, list) or not (gone := [text for text in said if text not in still and text in warnings]):
        return after
    document = {**after.document, "warnings": [text for text in warnings if text not in gone]}
    return replace(after, document=with_accepted(document, accepted_warnings(document)))


def _hand_operation(card_id: UUID, key: str, uow: UnitOfWork) -> tuple[ProjectTechcard, dict[str, Any]]:
    current = uow.techcards.get(card_id)
    if current is None:
        raise KeyError(f"Project techcard not found: {card_id}")
    stored = _stored_op(current, key) if current.status is TechcardStatus.ISSUED else None
    if stored is None:
        raise TechcardValidationError("Операция ЭТК не найдена" if current.status is TechcardStatus.ISSUED
                                      else "Электронной ТК нет — правка операции возможна после выдачи ЭТК")
    return current, stored


def operation_return_preview(card_id: UUID, key: str, uow: UnitOfWork) -> dict[str, Any]:
    """What «Вернуть операцию к шаблону» would change (`changes`: [{operation_key, label, field, old, new}]) — the confirmation
    names all of it — and `seen`, the mark the return is confirmed with. Reads only."""
    with uow:
        current, stored = _hand_operation(card_id, key, uow)
        fresh, changes = _as_template_fills(current, stored, _operation_template(current, stored, uow)[0])
        return {"changes": changes, "seen": _return_mark(fresh)}


def _returned_to_template(current: ProjectTechcard, stored: Mapping[str, Any], templates: Sequence[OperationCardTemplate],
                          command: ChangeProjectTechcardCommand, uow: UnitOfWork, *, seen: str | None = None) -> ProjectTechcard:
    """The hand edit of one operation dropped — a new revision whose `diff` keeps the text that went. `seen` — the mark of
    the operation the person confirmed (`_return_mark`), None — nothing but the edit mark changes."""
    fresh, changes = _as_template_fills(current, stored, templates)
    if seen is not None and seen != _return_mark(fresh):
        raise TechcardValidationError("Шаблон операции изменился, пока окно было открыто, — посмотрите ещё раз, что изменится в карте")
    key = operation_key(dict(stored))
    updated = _with_operation_override(current.edit_operation(key, fresh, command.now, live=True), key, None)
    document = current.document or {}
    source = document.get("source") if isinstance(document.get("source"), dict) else {}
    updated = replace(updated, document={**(updated.document or {}), "source": {
        **source, "templates": seen_versions(document, templates, current.updated_at)}})
    updated = _without_settled_warnings(current, _with_size_check(uow, current.document, updated), key)
    uow.techcards.save(updated)
    _record_revision(uow, updated, _revision(updated, _return_reason(fresh), command.actor, command.now,
                                             changes=changes))
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=updated.id, event_type="techcards.operation_returned", actor=command.actor, occurred_at=command.now,
        details={"operation_key": key, "revision": updated.revision},
    ))
    uow.commit()
    return updated


def return_operation_to_template(command: ReturnOperationToTemplateCommand, uow: UnitOfWork) -> ProjectTechcard:
    """«Вернуть операцию к шаблону»: the private copy of a hand-edited operation goes, the operation is filled from its
    template and follows it again. The way out for an edit the template can no longer take (review #1568 round 7)."""
    with uow:
        current, stored = _hand_operation(command.card_id, command.operation_key, uow)
        if current.version != command.expected_version:
            last = _last_revision(uow, current)
            if _already_returned(current, command.operation_key, command.actor, command.expected_version, last):
                return current
            raise TechcardValidationError(_changed_meanwhile(current, last))
        return _returned_to_template(current, stored, _operation_template(current, stored, uow)[0], command, uow, seen=command.seen)


def _route_lines(document: Mapping[str, Any] | None) -> list[str]:
    """The ПФ scheme as fitters read it, a line per block: «ПФ 1 «Нарезанные провода»: операции 1, 2» (+ «итоговый»),
    then the links between blocks; the computed totals are not part of it."""
    route = (document or {}).get("route")
    if not isinstance(route, Mapping):
        return []
    lines = []
    labels = {str(block.get("key")): str(block.get("label") or block.get("key") or "").strip()
              for block in route.get("blocks") or [] if isinstance(block, Mapping)}
    for block in route.get("blocks") or []:
        if not isinstance(block, Mapping):
            continue
        label = labels[str(block.get("key"))]
        ops = ", ".join(str(position) for position in block.get("ops") or [])
        name = _canon(block.get("name"))
        lines.append(f"ПФ {label}{f' «{name}»' if name else ''}: операции {ops}" + (" (итоговый)" if block.get("final") else "")
                     + (" (комплект)" if block.get("kit") else ""))
    for edge in route.get("edges") or []:
        if isinstance(edge, Mapping):
            per_unit = _shown(_canon(edge.get("per_unit")))
            source, target = (labels.get(str(edge.get(end)), str(edge.get(end))) for end in ("from", "to"))
            lines.append(f"Связь ПФ {source} → ПФ {target}" + (f": {per_unit} на изделие" if per_unit else "")
                         + (f" ({_canon(edge.get('item'))})" if _canon(edge.get("item")) else ""))
    return lines


def route_changes(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """What «Сохранить ПФ» changed: the blocks, their operations and links (`_route_canon`); [] — the same scheme."""
    if _route_canon(before) == _route_canon(after):
        return []
    return [{"operation_key": "", "label": "Схема ПФ", "field": "Схема ПФ",
             "old": _route_lines(before), "new": _route_lines(after)}]


def _route_canon(document: Mapping[str, Any] | None) -> object:
    route = (document or {}).get("route")
    if not isinstance(route, Mapping):
        return None
    blocks = [{key: block.get(key) for key in ("key", "name", "final", "kit", "ops", "components") if block.get(key) not in (None, False, "", [])}
              for block in route.get("blocks") or [] if isinstance(block, Mapping)]
    return _canon_tree({"blocks": blocks, "edges": route.get("edges") or []})


def save_project_route(command: SaveTechcardRouteCommand, uow: UnitOfWork) -> ProjectTechcard:
    """«Сохранить ПФ»: the ETK's operations grouped into semi-finished products by hand. An issued ETK gets a new
    revision (as an operation edit does); a draft just keeps the scheme. The operations and `build_config` stay."""
    with uow:
        current = _current(command, uow)
        if current.document is None:
            raise TechcardValidationError("Электронная техкарта ещё не собрана")
        try:
            route = _hand_route(current.document, command.route, generated=command.generated)
        except RouteError as error:
            raise TechcardValidationError(str(error)) from error
        document = deepcopy(current.document)
        document["route"] = route
        issued = current.status is TechcardStatus.ISSUED
        changes = route_changes(current.document, document)
        if issued and not changes:
            # The same ПФ as issued: no revision, no ТД change — the screen says «Изменений нет».
            return current
        updated = replace(
            current, document=document, revision=current.revision + 1 if issued else current.revision,
            version=current.version + 1, updated_at=command.now,
        )
        updated = _with_route_override(updated, _route_override(document))
        uow.techcards.save(updated)
        if issued:
            _record_revision(uow, updated, _revision(updated, command.reason, command.actor, command.now, changes=changes))
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=updated.id, event_type="techcards.route_edited",
            actor=command.actor, occurred_at=command.now,
            details={"revision": updated.revision, "blocks": len(route["blocks"]), "source": route["source"]},
        ))
        uow.commit()
        return updated


def card_version(card: OperationCardTemplate) -> str:
    """The version of an operation card as its edit form saw it: a hash of everything the card puts out (steps,
    tooling, texts, name, images). Timestamps stay out — they read back differently from SQLite and PostgreSQL."""
    content = json.dumps(card.document(), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(content.encode("utf-8")).hexdigest()[:16]


class OperationCardChanged(TemplateDraftConflict):
    """The card was changed after the form was opened (409): the form keeps what was typed."""


def _record_changed(current: OperationCardTemplate, when: str = "") -> OperationCardChanged:
    return OperationCardChanged(
        f"Карточку операции {current.code} изменили после того, как вы открыли правку{when}. Ваша правка не "
        "записана и осталась в форме: скопируйте нужное, нажмите «Отмена» и откройте карточку заново.")


def edit_operation_record(command: EditOperationRecordCommand, uow: UnitOfWork) -> OperationCardTemplate:
    """SUPPLYMAP TcRecordDb.gs tcRecordSave_: the record of one operation code is written whole; a new operation
    cannot be started this way — only an existing record is edited. Stamps who/when edited. The form's
    `base_version` must be the card's current version: a card changed meanwhile (another window, a saved sheet,
    «Сохранить также в шаблон» from an ETK) is refused, never overwritten."""
    try:
        edit = normalize_record_edit(command.record)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    with uow:
        current = uow.operation_cards.get(command.source_id)
        if current is None:
            raise KeyError(f"Operation card not found: {command.source_id}")
        if command.base_version != card_version(current):
            when = ""
            if current.changed_at:
                who = f", {current.changed_by}" if current.changed_by else ""
                when = f" ({current.changed_at:%d.%m.%Y %H:%M}{who})"
            raise _record_changed(current, when)
        if not uow.operation_cards.edit(current.code, edit, changed_at=command.now, changed_by=command.actor.name, over=current):
            raise _record_changed(current)  # another save came first
        uow.audit.add(AuditEvent(
            id=uuid4(),
            aggregate_id=UUID("00000000-0000-0000-0000-000000000018"),
            event_type="techcards.operation_record_edited",
            actor=command.actor,
            occurred_at=command.now,
            details={"code": current.code, "steps": str(len(edit.steps)), "tooling": str(len(edit.tooling)),
                     **({"name": f"{current.name} → {edit.name}"} if edit.name != current.name else {})},
        ))
        # As a reread gives it (a rename also moves the sheet title): its `card_version` is what the next save sends.
        saved = uow.operation_cards.get(command.source_id) or current.with_edit(
            edit, changed_at=command.now, changed_by=command.actor.name)
        uow.commit()
        return saved


# ── Новая операция: карточка-шаблон (БД.ТК) под новый код; строку БД.ОП пишет app/workflows/new_operation.py ──

MAX_OPERATION_CODE = 64
MAX_OPERATION_NAME = 200
_OPERATION_CODE = re.compile(r"^[^\s|]+$")
# Пустая карточка: шапка листа, как у шаблонов ERP, и один шаг-подсказка — без шага шаблон не читается.
BLANK_STEP = "‹опишите операцию›"
_BLANK_HEAD = (
    ("ПРЕДПРИЯТИЕ", "", "ОБОЗНАЧЕНИЕ ДОКУМЕНТА", "", "", "РЕВИЗИЯ", "РМ"),
    ("ООО «ЗЭП «ФРАКСИС»", "", "", "", "", "‹рев.›"),
    ("НАИМЕНОВАНИЕ ИЗДЕЛИЯ (СБОРКИ ПО КД)", "", "", "", "  КОД ИЗДЕЛИЯ", "НОМЕР ПРОЕКТА"),
    ("‹наименование изделия по КД›",),
    ("Обозначение", "", "Содержание операции"),
    ("", "№ ", "Наименование ", "", "", "", "№ Инв."),
    ("", "№ ", "ОПИСАНИЕ ОПЕРАЦИИ, ПРИМЕНЯЕМЫХ МАТЕРИАЛОВ И ОСНАСТКИ", "", "", "", "Допуск"),
    ("Операция", "1", BLANK_STEP, "", "", "", "-"),
)


@dataclass(frozen=True)
class NewOperation:
    code: str
    name: str
    copy_of: str = ""
    category: str = ""


def new_operation(code: object, name: object, copy_of: object = "", category: object = "") -> NewOperation:
    """The request cleaned and checked: the code becomes the title «КОД | Название» of the card, so it has no spaces
    and no «|»."""
    clean_code, clean_name = str(code or "").strip(), " ".join(str(name or "").split())
    if not clean_code:
        raise TechcardValidationError("Укажите номер операции")
    if len(clean_code) > MAX_OPERATION_CODE or not _OPERATION_CODE.match(clean_code):
        raise TechcardValidationError(
            f"Номер операции — до {MAX_OPERATION_CODE} знаков без пробелов и «|», например CUT_WIRE_auto")
    if not clean_name:
        raise TechcardValidationError("Укажите название операции")
    if len(clean_name) > MAX_OPERATION_NAME:
        raise TechcardValidationError(f"Название операции — до {MAX_OPERATION_NAME} знаков")
    return NewOperation(clean_code, clean_name, str(copy_of or "").strip(), " ".join(str(category or "").split()))


def operation_template_codes(uow: UnitOfWork) -> set[str]:
    return {row.code for row in uow.operation_cards.sheets()}


def create_operation_templates_in(
    operation: NewOperation, actor: Actor, now: datetime, uow: UnitOfWork,
) -> list[OperationCardTemplate]:
    """The card template of a new operation inside an open unit of work (nothing committed). Blank — the sheet head
    and one hint step; a copy — the template of `copy_of` with its steps, tooling, defects, safety and pictures, an ERP
    edit of the record included. Saved as an ERP sheet (`saved_at`)."""
    repo = uow.operation_cards
    catalog = repo.sheets()
    taken = operation.code.casefold()
    if any(row.code.casefold() == taken for row in catalog):
        raise TechcardValidationError(
            f"Операция с номером «{operation.code}» уже есть — номер операции должен быть уникальным")
    if operation.copy_of:
        source = next((row for row in catalog if row.code == operation.copy_of), None)
        if source is None:
            raise TechcardValidationError(f"Операции «{operation.copy_of}» для копии нет среди карточек операций")
    else:
        source = None
    title = f"{operation.code} | {operation.name}"
    edit: OperationRecordEdit | None = None
    if source is None:
        rows: list[list[str]] = [[title], *(list(row) for row in _BLANK_HEAD)]
        images, category = None, operation.category
    else:
        rows = [list(row) for row in source.raw_rows] or [[]]
        rows[0] = [title, *rows[0][1:]]
        images, category = source.images, operation.category or source.category
        current = repo.get(source.id)
        if current is not None and current.changed_at is not None:
            edit = OperationRecordEdit(
                name=operation.name, safety=current.safety, defects=current.defects, revision=current.revision,
                steps=current.steps, tooling=current.tooling,
            )
    template_id = make_template_id(title, (row.id for row in catalog))
    try:
        card = parse_operation_template(source_id=template_id, title=title, category=category, rows=rows, images=images)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    if card.code != operation.code:
        raise TechcardValidationError(f"Номер «{operation.code}» занят служебной карточкой — выберите другой")
    description = f"Новая операция, копия {operation.copy_of}" if source is not None else "Новая операция"
    repo.save_sheet(card, description=description, saved_at=now, saved_by=actor.name)
    if edit is not None:
        # Правка исходной записи переходит в копию (как tcRecordSave_ пишет запись целиком).
        repo.edit(operation.code, edit, changed_at=now, changed_by=actor.name)
        card = card.with_edit(edit, changed_at=now, changed_by=actor.name)
    return [card]


# «Создать шаблон» для операции, которая уже есть в справочнике операций (БД.ОП), а шаблона техкарты у неё нет — строки
# закупки и другие операции только справочника (обход 21.12, TCT-15). Строка БД.ОП не создаётся и не меняется: код,
# название и нормы времени остаются её. `find_operation(uow, code)` — (код, как он записан в БД.ОП; название; причина
# архива или None), операции нет — None.
OperationLookup = Callable[[Any, str], "tuple[str, str, str | None] | None"]


def create_template_for_operation(
    code: object, actor: Actor, now: datetime, uow: UnitOfWork, find_operation: OperationLookup,
) -> OperationCardTemplate:
    """The blank card template of an operation that already has its БД.ОП row and no template, in one transaction with
    the check; journaled. Refused: no code, no such operation, an archived one, a template already there."""
    wanted = str(code or "").strip()
    if not wanted:
        raise TechcardValidationError("Укажите номер операции")
    with uow:
        serialise = getattr(uow, "serialise", None)
        if callable(serialise):
            serialise()
        found = find_operation(uow, wanted)
        if found is None:
            raise TechcardValidationError(
                f"Операции «{wanted}» нет в справочнике операций (БД.ОП) — заведите её кнопкой «Новая операция»")
        stored_code, name, archived = found
        if archived is not None:
            why = f" (причина: {archived})" if archived else ""
            raise TechcardValidationError(f"Операция «{stored_code}» в архиве{why} — верните её из архива, потом заводите шаблон")
        if any(row.code.casefold() == stored_code.casefold() for row in uow.operation_cards.sheets()):
            raise TechcardValidationError(
                f"У операции «{stored_code}» шаблон техкарты уже есть — откройте его в «Шаблонах техкарт»")
        [card] = create_operation_templates_in(NewOperation(stored_code, " ".join(name.split()) or stored_code), actor, now, uow)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=UUID("00000000-0000-0000-0000-000000000018"),
            event_type="techcards.operation_template_created", actor=actor, occurred_at=now,
            details={"code": stored_code, "name": card.title, "template": card.source_id},
        ))
        uow.commit()
    return card


TEMPLATE_IMPACT_SHOWN = 10


def cards_waiting_for_template(code: str, uow: UnitOfWork) -> tuple[int, list[str]]:
    """Issued ETKs holding an operation of `code` without its card (`card` empty): the automatic refresh gives each of them a
    revision «обновлено по справочнику» once the template exists. (count, up to 10 «проект · КБ», in list order)."""
    wanted = code.strip().casefold()
    found: list[str] = []
    if not wanted:
        return 0, found
    for card in uow.techcards.list():
        if card.status is not TechcardStatus.ISSUED or not isinstance(card.document, Mapping):
            continue
        for op in card.document.get("operations") or []:
            if (isinstance(op, Mapping) and not op.get("card")
                    and str(op.get("code") or op.get("opNum") or "").strip().casefold() == wanted):
                found.append(f"{card.project} · {card.item_index}")
                break
    return len(found), found[:TEMPLATE_IMPACT_SHOWN]


# Кто «сохранил» шаблон поставки ERP: по этой подписи сид отличает свой шаблон от пересохранённого человеком.
ERP_TEMPLATE_AUTHOR = "ERP (шаблоны поставки)"


@dataclass(frozen=True)
class SeedErpTemplatesCommand:
    templates: tuple[dict[str, Any], ...]
    actor: Actor
    now: datetime


def seed_erp_templates(command: SeedErpTemplatesCommand, uow: UnitOfWork) -> dict[str, list[str]]:
    """Шаблоны карт поставки ERP (`backend/data/techcard-library-erp.json`) — в библиотеку как сохранённые в ERP.
    Нет шаблона — создаётся; свой прежний — обновляется, если поставка изменилась; пересохранённый человеком,
    пришедший из базовой библиотеки с тем же id или код, у которого в библиотеке уже есть шаблон, — не трогается."""
    result: dict[str, list[str]] = {"created": [], "updated": [], "kept": []}
    cards = []
    for item in command.templates:
        try:
            cards.append(parse_operation_template(
                source_id=str(item.get("id") or ""), title=str(item.get("title") or ""),
                category=str(item.get("category") or ""), rows=item.get("rows") or [], images=item.get("images"),
            ))
        except ValueError as error:
            raise TechcardValidationError(str(error)) from error
    with uow:
        repo = uow.operation_cards
        codes = {item.code.casefold(): item.id for item in repo.sheets()}
        for card in cards:
            row = repo.sheet(card.source_id)
            same = row is not None and [list(item) for item in row.raw_rows or []] == [list(item) for item in card.raw_rows]
            other = codes.get(card.code.casefold(), card.source_id) != card.source_id  # один шаблон на код
            if other or row is not None and (row.saved_by != ERP_TEMPLATE_AUTHOR or same):
                result["kept"].append(card.title)
                continue
            repo.save_sheet(card, description="Шаблон ERP (в БД.ТК SUPPLYMAP его нет)", saved_at=command.now,
                            saved_by=ERP_TEMPLATE_AUTHOR)
            result["updated" if row is not None else "created"].append(card.title)
        if result["created"] or result["updated"]:
            uow.audit.add(AuditEvent(
                id=uuid4(), aggregate_id=UUID("00000000-0000-0000-0000-000000000018"),
                event_type="techcards.erp_templates_seeded", actor=command.actor, occurred_at=command.now,
                details={"created": "; ".join(result["created"]), "updated": "; ".join(result["updated"])},
            ))
        uow.commit()
    return result


@dataclass(frozen=True)
class LoadOperationLibraryCommand:
    templates: tuple[dict[str, Any], ...]
    actor: Actor
    now: datetime


def load_operation_library(command: LoadOperationLibraryCommand, uow: UnitOfWork) -> int:
    """The base templates (`backend/data/techcard-library.json`) into a fresh database — only while the library is
    empty: after that the templates live in ERP and are edited there. Returns how many were loaded (0 — the library
    already has templates)."""
    try:
        cards = parse_operation_library(command.templates)
    except ValueError as error:
        raise TechcardValidationError(str(error)) from error
    with uow:
        if uow.operation_cards.metadata() is not None:
            return 0
        uow.operation_cards.load(cards, imported_at=command.now)
        uow.audit.add(AuditEvent(
            id=uuid4(), aggregate_id=UUID("00000000-0000-0000-0000-000000000018"),
            event_type="techcards.operation_library_loaded", actor=command.actor, occurred_at=command.now,
            details={"templates": str(len(cards))},
        ))
        uow.commit()
    return len(cards)
