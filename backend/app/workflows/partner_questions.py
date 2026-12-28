"""«Партнёр изменил КБ, по которой уже работали»: the change waits in the project card for a person (28.12.2026).

The poll (`partner_projects`) compares the partner's list with our card and hands over what it did not apply — the КБ with a
history (`kb_history`) and the new КБ whose index is taken. `sync_questions` keeps one open question per КБ: the same
version of his КБ asks once, another one closes the old question and asks anew, a difference that is gone closes it by
itself. What a person has decided about a version of his КБ holds until he sends something else.

`decide_question` — «Принять вариант партнёра» or «Оставить наш»: one write transaction under the project lock, over the
card version the person saw, on a question still open. Accepting writes his КБ over ours (`accepted_assembly`), the run
change to the project journal, a comment with the КБ and the audit event with every changed row; then, in their own
transactions as after any card change, the reserves follow the card, a new КБ or run goes to the shipping queue, rows without
a name to the names queue. The ЭТК, the drawings and the kit requests of the КБ stay as they are — the screen says so."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
import logging
import re
from typing import Any
from uuid import UUID, uuid4

from app.modules.fulfillment.domain import item_index_key
from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository
from app.modules.production.plan import PLAN_KINDS, PlanEvent, normalize_project_number
from app.modules.shipping.infrastructure import SqlAlchemyFinishedGoodsRepository
from app.modules.techcards.kitsets import (
    KitAssembly, KitComponent, Kitset, KitsetNotFound, KitsetValidationError, component_unit, project_key,
)
from app.modules.techcards.partner_feed import (
    HELD_NEW, RUN_KEPT, HeldKb, PartnerAssembly, PartnerProject, RowChange, accepted_assembly, kb_index, pair_assemblies,
)
from app.modules.techcards.partner_question_infrastructure import ACCEPTED, KEPT, WITHDRAWN, PartnerQuestion, QuestionMark
from app.shared.clock import SHOP_TZ
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import kitset_reserve as reserve_flow
from app.workflows.kb_exclusion import _begin, _fresh
from app.workflows.kb_history import KbHistory
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate
from app.workflows.run_journal import record_run_changes

INDEX_TAKEN = "под этим индексом у нас другая КБ"
PARTNER = "ERP партнёра"
JOURNAL_FIELD = "partner_question"
_log = logging.getLogger(__name__)


# ── The poll: one open question per КБ ───────────────────────────────────


def _key(kind: str, index: str) -> tuple[bool, str]:
    return kind == HELD_NEW, index.strip().upper()


def compare_questions(held: Iterable[HeldKb], marks: Iterable[QuestionMark]) -> tuple[list[UUID], list[HeldKb]]:
    """→ (open questions whose difference is gone or another one now, changes nobody was asked about yet)."""
    open_, last, new_decided = {}, {}, set()
    for mark in marks:  # oldest first
        if mark.decision is None:
            open_[_key(mark.kind, mark.index)] = mark
        elif mark.kind == HELD_NEW:
            new_decided.add(mark.digest)  # a new КБ has no index of ours: his list may move it
        else:
            last[_key(mark.kind, mark.index)] = mark.digest
    ask = []
    for change in held:
        key = _key(change.kind, change.index)
        standing = open_.get(key)
        if standing is not None and standing.digest == change.digest:
            del open_[key]
        elif change.digest not in new_decided if change.kind == HELD_NEW else last.get(key) != change.digest:
            ask.append(change)
    return [mark.id for mark in open_.values()], ask


def why_held(change: HeldKb, history: KbHistory, kitset: Kitset | None) -> str:
    """A new КБ of his on the index of another КБ of ours: the work under that index is of ours, not of his."""
    if change.kind == HELD_NEW and kitset is not None and any(kb_index(item.index) == change.index for item in kitset.assemblies):
        return INDEX_TAKEN
    return history.why(change.index)


def sync_questions(uow, partner: PartnerProject, kitset: Kitset, held: Iterable[HeldKb], history: KbHistory,
                   now: datetime) -> tuple[HeldKb, ...]:
    """In the poll's write transaction, under the project lock. → the changes asked about now."""
    gone, ask = compare_questions(held, uow.partner_questions.marks([kitset.project]).get(project_key(kitset.project), ()))
    for question_id in gone:
        uow.partner_questions.decide(question_id, WITHDRAWN, PARTNER, now)
    for change in ask:
        uow.partner_questions.ask(
            project=kitset.project, index=change.index, kind=change.kind, partner_number=partner.number,
            partner=change.partner, ours=kitset.assembly(change.index), digest=change.digest,
            why=why_held(change, history, kitset), now=now)
    return tuple(ask)


# ── What accepting would do ──────────────────────────────────────────────


@dataclass(frozen=True)
class Outcome:
    index: str
    before: KitAssembly | None
    after: KitAssembly
    changes: tuple[RowChange, ...]

    @property
    def run_note(self) -> str:
        return next((change.detail for change in self.changes if change.kind == RUN_KEPT), "")


def _free_index(kitset: Kitset, wanted: str) -> str:
    """The partner's index when our card has no such КБ, else the next number after the last one."""
    taken = {kb_index(item.index) for item in kitset.assemblies}
    if wanted not in taken:
        return wanted
    numbers = [int(found[1]) for index in taken if (found := re.fullmatch(r"КБ(\d+)", index))]
    return f"КБ{max(numbers, default=0) + 1}"


def made(session, project: str) -> dict[str, Decimal]:
    """КБ → how much of it is accepted or shipped: its run never goes below."""
    found: dict[str, Decimal] = {}
    for good in SqlAlchemyFinishedGoodsRepository(session).for_project(project):
        key = item_index_key(good.item_index)
        found[key] = max(found.get(key, Decimal("0")), good.accepted, good.sent)
    return found


def outcome_of(question: PartnerQuestion, kitset: Kitset, floors: dict[str, Decimal]) -> Outcome | None:
    """The card as it is now with the partner's variant of this КБ; None — our КБ is not in the card any more."""
    if question.kind == HELD_NEW:
        index, before = _free_index(kitset, question.index), None
    else:
        before = kitset.assembly(question.index)
        if before is None:
            return None
        index = before.index
    after, changes = accepted_assembly(before, question.partner, index=index,
                                       floor=floors.get(item_index_key(index), Decimal("0")))
    return Outcome(index, before, after, changes)


def _pairs(outcome: Outcome) -> list[tuple[KitComponent | None, KitComponent | None]]:
    """Row now, row after. The merge keeps our rows in their places and puts new ones after them."""
    before = outcome.before.components if outcome.before is not None else ()
    after = outcome.after.components
    return [(old, after[place]) for place, old in enumerate(before)] + [(None, row) for row in after[len(before):]]


def _number(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def question_payload(question: PartnerQuestion, outcome: Outcome, units: dict[str, str] | None) -> dict[str, Any]:
    rows, same = [], 0
    for old, new in _pairs(outcome):
        had, has = (Decimal("0") if row is None else row.per_unit for row in (old, new))
        if (had, old is not None and old.tolling) == (has, new.tolling) or not (had or has):
            same += bool(had)
            continue
        rows.append({
            "art": new.article, "name": new.name, "unit": component_unit(new, units), "before": _number(had), "after": _number(has),
            "change": "added" if not had else "removed" if not has else "changed",
            "tolling": {"before": old is not None and old.tolling, "after": new.tolling},
        })
    before, after = outcome.before, outcome.after
    asked = question.asked_at if question.asked_at.tzinfo is not None else question.asked_at.replace(tzinfo=SHOP_TZ)
    return {
        "id": str(question.id), "kind": question.kind, "index": outcome.index, "why": question.why, "asked_at": asked.isoformat(),
        "partner_number": question.partner_number,
        "partner_index": question.partner.index if question.partner is not None else None,
        "name": {"before": before.name if before is not None else None, "after": after.name},
        "run": {"before": _number(before.run) if before is not None else None, "after": _number(after.run), "note": outcome.run_note},
        "rows": rows, "same": same,
    }


def open_questions(project: str, techcards_uow: Callable[[], Any], units: dict[str, str] | None) -> dict[str, Any]:
    """The card's block: every open question with the КБ as it is now and as accepting would make it."""
    with techcards_uow() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
        questions = uow.partner_questions.open_of(kitset.project)
        floors = made(uow.session, kitset.project) if questions else {}
    found = [(question, outcome_of(question, kitset, floors)) for question in questions]
    return {"project": kitset.project, "version": kitset.version, "questions": [
        question_payload(question, outcome, units) for question, outcome in found if outcome is not None]}


# ── The decision ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DecideCommand:
    project: str
    question_id: UUID
    accept: bool
    expected_version: int
    actor: Actor
    now: datetime


@dataclass
class DecideResult:
    kitset: Kitset
    index: str
    accepted: bool
    errors: list[str] = field(default_factory=list)  # what did not follow the card: reserves, shipping, names

    def payload(self) -> dict[str, Any]:
        return {"project": self.kitset.project, "version": self.kitset.version, "index": self.index,
                "accepted": self.accepted, "errors": self.errors}


ALREADY = "Этот вопрос уже закрыт: его решил другой человек или партнёр прислал новое. Обновите карточку."


def decide_question(
    command: DecideCommand, techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any] | None,
    shipping_uow: Callable[[], Any] | None, *, enqueue_names: Callable[[str], None] | None = None,
    reference_units: dict[str, str] | None = None,
) -> DecideResult:
    """See the module doc. Refusals: unknown card (404), a card or a question changed since (409), a new КБ the next poll
    could not tell from another one (422)."""
    actor, now = command.actor, command.now
    with techcards_uow() as uow:
        _begin(uow, command.project)
        current = _fresh(uow, command.project, command.expected_version)
        question = uow.partner_questions.get(current.project, command.question_id)
        if question is None or question.decision is not None:
            raise ConcurrentKitsetUpdate(ALREADY)
        outcome = outcome_of(question, current, made(uow.session, current.project))
        if outcome is None:
            raise ConcurrentKitsetUpdate(ALREADY)
        updated = current
        if command.accept and outcome.before != outcome.after:
            updated = _with(current, outcome, actor, now)
            uow.kitsets.save(updated, expected_version=current.version)
            record_run_changes(uow, current, updated, reason="принят вариант ERP партнёра", who=actor.name, now=now)
        if not uow.partner_questions.decide(question.id, ACCEPTED if command.accept else KEPT, actor.name, now):
            raise ConcurrentKitsetUpdate(ALREADY)
        said = (f"{outcome.index}: принят вариант ERP партнёра" if command.accept
                else f"{outcome.index}: оставлен наш вариант, изменение ERP партнёра не принято")
        SqlAlchemyPlanEventRepository(uow.session).add(PlanEvent(
            project=normalize_project_number(current.project), occurred_at=now, who=actor.name, kind=PLAN_KINDS["note"],
            text=said, item_index=outcome.index.strip().upper(), field=JOURNAL_FIELD))
        _audit(uow, current, question, outcome, command.accept, actor, now)
        uow.commit()
    result = DecideResult(updated, outcome.index, command.accept)
    if updated is not current:
        _follow(result, outcome, actor, now, techcards_uow, fulfillment_uow, shipping_uow, enqueue_names, reference_units)
    return result


def _with(current: Kitset, outcome: Outcome, actor: Actor, now: datetime) -> Kitset:
    if outcome.before is not None:
        assemblies = tuple(outcome.after if item.index == outcome.index else item for item in current.assemblies)
    else:
        assemblies = (*current.assemblies, outcome.after)
        if pair_assemblies(assemblies, (PartnerAssembly(index="", name=outcome.after.name, run=outcome.after.run),)) != {len(assemblies) - 1: 0}:
            raise KitsetValidationError(
                "У новой КБ партнёра нет своего обозначения или названия — её не отличить от других. Заведите её вручную.")
    return replace(current, assemblies=assemblies, version=current.version + 1, updated_at=now, updated_by=actor.name)


def _audit(uow, current: Kitset, question: PartnerQuestion, outcome: Outcome, accept: bool, actor: Actor, now: datetime) -> None:
    rows = [f"{(new or old).article}: {_number(old.per_unit) if old is not None else 'нет'} → {_number(new.per_unit)}"
            for old, new in _pairs(outcome) if old is None or old.per_unit != new.per_unit]
    before = outcome.before
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=actor.id,
        event_type="techcards.partner_change_accepted" if accept else "techcards.partner_change_kept", actor=actor, occurred_at=now,
        details={
            "project": current.project, "item_index": outcome.index, "partner": question.partner_number,
            "question": str(question.id), "why": question.why,
            "name": outcome.after.name if before is None or before.name == outcome.after.name
            else f"{before.name} → {outcome.after.name}",
            "rows": rows,
        }))


def _follow(result: DecideResult, outcome: Outcome, actor: Actor, now: datetime, techcards_uow, fulfillment_uow, shipping_uow,
            enqueue_names, units) -> None:
    from app.workflows.project_kitset import queue_kitset_shipping

    kitset = result.kitset
    error = reserve_flow.resync_project(kitset.project, actor, now, techcards_uow, fulfillment_uow, reference_units=units)
    if error:
        result.errors.append(f"резервы: {error}")
    if shipping_uow is not None and (outcome.before is None or outcome.before.run != outcome.after.run):
        try:
            queue_kitset_shipping(kitset, actor, now, shipping_uow)
        except Exception as failed:  # noqa: BLE001 — the decision is committed; the person sees what did not follow
            _log.exception("partner question %s: shipping", kitset.project)
            result.errors.append(f"готовая продукция: {failed}")
    if enqueue_names is not None and any(not row.name.strip() for row in outcome.after.components):
        try:
            enqueue_names(kitset.project)
        except Exception as failed:  # noqa: BLE001
            _log.exception("partner question %s: names", kitset.project)
            result.errors.append(f"наименования: {failed}")
