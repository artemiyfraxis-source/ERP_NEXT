"""«Партнёр изменил КБ, по которой уже работали»: the change waits in the project card for a person (28.12.2026).

The poll (`partner_projects`) compares the partner's list with our card and hands over what it did not apply — the КБ with a
history (`kb_history`) or a person's decision, and the new КБ whose index is taken. There is a question when accepting would
change the КБ in something worth asking (`partner_feed._held`, `_asks`): not in «% брака» alone, not over a number a person
typed while he sends the same one. `sync_questions` keeps one open question per КБ: the same version
of his КБ asks once, another one closes the old question and asks anew, a difference that is gone closes it by itself. A КБ
taken off the order and a cancelled project are not asked about; a project he no longer sends has nothing to ask.

A КБ with an open question, or whose last decision is «оставить наш», is not rewritten even when its history is gone: a
person has the word (`Guard`).

`decide_question` — «Принять вариант партнёра» or «Оставить наш»: one write transaction under the project lock, over the
card version the person saw, on a question still open. Accepting writes his КБ over ours (`accepted_assembly`), the run
change to the project journal, a comment with the КБ and the audit event with every changed row; then, in their own
transactions as after any card change, the reserves follow the card, a new КБ or run goes to the shipping queue, rows without
a name to the names queue. The ЭТК, the drawings and the kit requests of the КБ stay as they are — the screen says so."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import logging
import re
from typing import Any
from uuid import UUID, uuid4

from app.modules.production.infrastructure import SqlAlchemyPlanEventRepository, SqlAlchemyPlanProjectRepository
from app.modules.production.plan import (
    PLAN_KINDS, PlanEvent, normalize_project_number, project_terminal, summarize_journal,
)
from app.modules.techcards.kitsets import (
    KitAssembly, Kitset, KitsetNotFound, KitsetValidationError, component_unit, project_key,
)
from app.modules.techcards.partner_feed import (
    HELD_DROPPED, HELD_NEW, MISSING_POLLS, ROW_FIELDS, HeldKb, PartnerAssembly, PartnerProject, accepted_assembly, differing_rows, kb_index,
    pair_assemblies, typed_over,
)
from app.modules.techcards.partner_question_infrastructure import (
    ACCEPTED, KEPT, WITHDRAWN, PartnerQuestion, QuestionMark, assembly_json,
)
from app.shared.clock import SHOP_TZ
from app.shared.events import AuditEvent
from app.shared.identity import Actor
from app.workflows import kitset_reserve as reserve_flow
from app.workflows.kb_exclusion import _begin, _fresh
from app.workflows.kb_history import KbHistory, kb_history
from app.workflows.kitset_reserve import ConcurrentKitsetUpdate
from app.workflows.run_journal import record_run_changes

INDEX_TAKEN = "под этим индексом у нас другая КБ"
DECIDED = "раньше решили оставить наш вариант"
NOT_IN_FEED = ("Партнёр этот проект больше не присылает — его вариант устарел, принять его нельзя. «Оставить наш» можно; "
               "вопрос закроется и сам.")
PARTNER = "ERP партнёра"
JOURNAL_FIELD = "partner_question"
_log = logging.getLogger(__name__)


# ── The poll: one open question per КБ ───────────────────────────────────


def _key(kind: str, index: str) -> tuple[bool, str]:
    return kind == HELD_NEW, kb_index(index)  # «KБ5» of an old card and «КБ5» are one КБ


def _last(marks: Iterable[QuestionMark]) -> dict[tuple[bool, str], QuestionMark]:
    """Question kind and КБ → the last thing said about it: the open question, else the last decision."""
    found: dict[tuple[bool, str], QuestionMark] = {}
    for mark in sorted(marks, key=lambda item: item.decision is None):  # oldest decision first, the open ones after them
        found[_key(mark.kind, mark.index)] = mark
    return found


@dataclass(frozen=True)
class Guard:
    """Which КБ the partner's feed does not rewrite, and why."""

    history: KbHistory
    marks: tuple[QuestionMark, ...] = ()

    def _said(self, new: bool, index: str) -> bool:
        mark = _last(self.marks).get(_key(HELD_NEW if new else "", index))
        return mark is not None and mark.decision != ACCEPTED

    def protects(self, index: str) -> bool:
        return self.history.has(index) or self._said(False, index)

    def takes(self, index: str) -> bool:
        """The index of a new КБ of his: work of a КБ the card has lost lies on it, or a person has not taken it."""
        return self.history.has(index) or self._said(True, index)

    def why(self, change: HeldKb, kitset: Kitset | None) -> str:
        if change.kind == HELD_NEW and kitset is not None and any(kb_index(item.index) == change.index for item in kitset.assemblies):
            return INDEX_TAKEN  # the work under that index is of our КБ, not of his
        return self.history.why(change.index) or (DECIDED if self._said(change.kind == HELD_NEW, change.index) else "")


def compare_questions(held: Iterable[HeldKb], marks: Iterable[QuestionMark]) -> tuple[list[UUID], list[HeldKb]]:
    """→ (open questions whose difference is gone or another one now, changes nobody was asked about yet)."""
    marks = tuple(marks)
    open_ = {_key(mark.kind, mark.index): mark for mark in marks if mark.decision is None}
    decided = {_key(mark.kind, mark.index): mark.digest for mark in marks if mark.decision is not None}
    # A new КБ of his has no index of ours, and his list may move it.
    new_decided = {mark.digest for mark in marks if mark.kind == HELD_NEW and mark.decision is not None}
    ask = []
    for change in held:
        key = _key(change.kind, change.index)
        standing = open_.get(key)
        if standing is not None and standing.digest == change.digest:
            del open_[key]
        elif change.digest not in new_decided if change.kind == HELD_NEW else decided.get(key) != change.digest:
            ask.append(change)
    return [mark.id for mark in open_.values()], ask


def asked_about(uow, kitset: Kitset, held: Iterable[HeldKb]) -> tuple[HeldKb, ...]:
    """Without the КБ nobody is asked about: taken off the order, or of a cancelled project."""
    held = tuple(item for item in held if item.kind == HELD_NEW or kitset.exclusion(item.index) is None)
    return () if held and _cancelled(uow.session, kitset.project) else held


def _cancelled(session, project: str) -> bool:
    key = normalize_project_number(project)
    snapshot = next((item for item in SqlAlchemyPlanProjectRepository(session).list()
                     if normalize_project_number(item.project) == key), None)
    return bool(project_terminal(snapshot, summarize_journal(SqlAlchemyPlanEventRepository(session).of_project(project)).get(key)))


def sync_questions(uow, partner: PartnerProject, kitset: Kitset, held: Iterable[HeldKb], guard: Guard,
                   now: datetime) -> tuple[HeldKb, ...]:
    """In the poll's write transaction, under the project lock. → the changes asked about now."""
    held = asked_about(uow, kitset, held)
    gone, ask = compare_questions(held, guard.marks)
    standing = {_key(mark.kind, mark.index): mark for mark in guard.marks if mark.decision is None}
    for change in held:  # the same question: what is not asked about (his «% брака», suppliers) may have moved
        mark = standing.get(_key(change.kind, change.index))
        if mark is not None and mark.digest == change.digest and change.partner is not None:
            uow.partner_questions.refresh(mark.id, change.partner)
    for question_id in gone:
        uow.partner_questions.decide(question_id, WITHDRAWN, PARTNER, now)
    for change in ask:
        uow.partner_questions.ask(
            project=kitset.project, index=change.index, kind=change.kind, partner_number=partner.number,
            partner=change.partner, ours=kitset.assembly(change.index), digest=change.digest,
            why=guard.why(change, kitset), now=now)
    return tuple(ask)


def breakdown(asked: Iterable[HeldKb]) -> str:
    """How many questions are about what, without names. One КБ may be in several."""
    asked = tuple(asked)
    parts = (
        ("название / обозначение", sum("name" in item.about for item in asked)), ("тираж", sum("run" in item.about for item in asked)),
        ("строки состава", sum("rows" in item.about for item in asked)),
        ("партнёр убрал КБ", sum(item.kind == HELD_DROPPED for item in asked)),
        ("новая КБ на занятом номере", sum(item.kind == HELD_NEW for item in asked)))
    return " · ".join(f"{label}: {count}" for label, count in parts)


# ── What accepting would do ──────────────────────────────────────────────


@dataclass(frozen=True)
class Outcome:
    index: str
    before: KitAssembly | None
    after: KitAssembly
    run_note: str = ""

    @property
    def variant(self) -> str:
        """The КБ accepting would leave, every field of it, as one mark. The window shows it and sends it back: his «% брака» or a
        supplier may move inside an open question, and nobody accepts what he has not seen."""
        return hashlib.sha256(json.dumps(assembly_json(self.after), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _free_index(kitset: Kitset, wanted: str, history: KbHistory) -> str:
    """The partner's index when neither our card nor any work has it, else the next number after the last one: a КБ the card
    has lost still owns its index — its ЭТК, goods and requests are found by it."""
    taken = {kb_index(item.index) for item in kitset.assemblies} | history.indexes
    if wanted not in taken:
        return wanted
    numbers = [int(found[1]) for index in taken if (found := re.fullmatch(r"КБ(\d+)", index))]
    return f"КБ{max(numbers, default=0) + 1}"


def outcome_of(question: PartnerQuestion, kitset: Kitset, history: KbHistory) -> Outcome | None:
    """The card as it is now with the partner's variant of this КБ; None — our КБ is not in the card any more, or is taken off
    the order."""
    if question.kind == HELD_NEW:
        index = _free_index(kitset, question.index, history)
        return Outcome(index, None, accepted_assembly(None, question.partner, index=index))
    before = kitset.assembly(question.index)
    if before is None or kitset.exclusion(question.index) is not None:
        return None
    floor = history.made(before.index)
    after = accepted_assembly(before, question.partner, index=before.index, floor=floor)
    kept = question.partner is not None and not before.run_manual and after.run != question.partner.run
    return Outcome(before.index, before, after,
                   f"тираж остаётся {_number(before.run)}: столько уже сделано" if kept else "")


def _number(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def question_payload(question: PartnerQuestion, outcome: Outcome, units: dict[str, str] | None) -> dict[str, Any]:
    before, after = outcome.before, outcome.after
    rows = []
    for old, new in differing_rows(before, after):
        def both(name: str, words: Callable[[Any], str] = str) -> dict[str, str | None]:
            return {"before": None if old is None else words(getattr(old, name)), "after": words(getattr(new, name))}

        had, has = Decimal("0") if old is None else old.per_unit, new.per_unit
        rows.append({
            "art": new.article, "name": new.name, "unit": component_unit(new, units), "before": _number(had), "after": _number(has),
            "change": "added" if not had else "removed" if not has else "changed",
            "scrap": both("scrap_pct", _number), "type": both("type"),
            "tolling": {"before": old is not None and old.tolling, "after": new.tolling},
            "typed": old is not None and typed_over(old),
        })
    live = sum(row.per_unit > 0 for row in before.components) if before is not None else 0
    asked = question.asked_at if question.asked_at.tzinfo is not None else question.asked_at.replace(tzinfo=SHOP_TZ)
    return {
        "id": str(question.id), "variant": outcome.variant, "kind": question.kind, "index": outcome.index, "why": question.why, "asked_at": asked.isoformat(),
        "partner_number": question.partner_number,
        "partner_index": question.partner.index if question.partner is not None else None,
        "name": {"before": before.name if before is not None else None, "after": after.name},
        "run": {"before": _number(before.run) if before is not None else None, "after": _number(after.run), "note": outcome.run_note},
        "rows": rows, "same": live - sum(row["change"] != "added" for row in rows),
    }


def open_questions(project: str, techcards_uow: Callable[[], Any], units: dict[str, str] | None) -> dict[str, Any]:
    """The card's block: every open question with the КБ as it is now and as accepting would make it."""
    with techcards_uow() as uow:
        kitset = uow.kitsets.get(project)
        if kitset is None:
            raise KitsetNotFound(f"Карточка набора «{project}» не найдена")
        questions = uow.partner_questions.open_of(kitset.project)
        history = kb_history(uow.session, kitset.project, kitset) if questions else KbHistory({})
    found = [(question, outcome_of(question, kitset, history)) for question in questions]
    shown = sorted(((question, outcome) for question, outcome in found if outcome is not None),
                   key=lambda item: (item[0].kind == HELD_NEW, _natural(item[1].index)))
    return {"project": kitset.project, "version": kitset.version, "questions": [
        question_payload(question, outcome, units) for question, outcome in shown]}


def _natural(index: str) -> tuple[int, str]:
    number = re.search(r"\d+", index)
    return int(number[0]) if number else 0, index


def still_sent(uow, project: str) -> bool:
    """The partner lists the project: its link was in the last counted poll and is not on the exclusion list."""
    from app.workflows.partner_projects import load_exclude

    link = uow.partner_projects.by_our_key(project_key(project))
    return link is not None and link.missing_polls == 0 and link.project_key not in load_exclude()


def close_left(uow, marks: dict[str, list[QuestionMark]], exclude: Collection[str], now: datetime) -> list[str]:
    """Open questions of projects he does not send any more — missing from the feed (`MISSING_POLLS` in a row), excluded or no
    longer linked — are closed: his variant is old. → the project keys. A project that comes back is asked about anew."""
    links = {link.our_project_key: link for link in uow.partner_projects.list() if link.our_project_key}
    closed = []
    for key, mine in marks.items():
        link = links.get(key)
        if link is not None and link.project_key not in exclude and link.missing_polls < MISSING_POLLS:
            continue
        ids = [mark.id for mark in mine if mark.decision is None]
        for question_id in ids:
            uow.partner_questions.decide(question_id, WITHDRAWN, PARTNER, now)
        if ids:
            closed.append(key)
    return closed


# ── The decision ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class DecideCommand:
    project: str
    question_id: UUID
    accept: bool
    expected_version: int
    variant: str  # `Outcome.variant` of what the person was shown; accepting anything else is refused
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


CHANGED = "Вариант партнёра изменился, пока окно было открыто, — посмотрите ещё раз."
ALREADY = "Этот вопрос уже закрыт: его решил другой человек или партнёр прислал новое. Обновите карточку."


def decide_question(
    command: DecideCommand, techcards_uow: Callable[[], Any], fulfillment_uow: Callable[[], Any] | None,
    shipping_uow: Callable[[], Any] | None, *, enqueue_names: Callable[[str], None] | None = None,
    reference_units: dict[str, str] | None = None,
) -> DecideResult:
    """See the module doc. Refusals: unknown card (404), a card, a question or his variant changed since (409), a new КБ the
    next poll could not tell from another one, a project he no longer sends (422)."""
    actor, now = command.actor, command.now
    with techcards_uow() as uow:
        _begin(uow, command.project)
        current = _fresh(uow, command.project, command.expected_version)
        question = uow.partner_questions.get(current.project, command.question_id)
        if question is None or question.decision is not None:
            raise ConcurrentKitsetUpdate(ALREADY)
        outcome = outcome_of(question, current, kb_history(uow.session, current.project, current))
        if outcome is None:
            raise ConcurrentKitsetUpdate(ALREADY)
        if command.accept and not still_sent(uow, current.project):
            raise KitsetValidationError(NOT_IN_FEED)
        if command.accept and command.variant != outcome.variant:
            raise ConcurrentKitsetUpdate(CHANGED)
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
    before = outcome.before
    rows = [f"{new.article}: " + "; ".join(
        f"{label} {_words(getattr(old, name)) if old is not None else 'нет'} → {_words(getattr(new, name))}"
        for name, label in ROW_FIELDS.items() if old is None or getattr(old, name) != getattr(new, name))
        for old, new in differing_rows(before, outcome.after)]
    uow.audit.add(AuditEvent(
        id=uuid4(), aggregate_id=actor.id,
        event_type="techcards.partner_change_accepted" if accept else "techcards.partner_change_kept", actor=actor, occurred_at=now,
        details={
            "project": current.project, "item_index": outcome.index, "partner": question.partner_number,
            "question": str(question.id), "why": question.why,
            "name": outcome.after.name if before is None or before.name == outcome.after.name
            else f"{before.name} → {outcome.after.name}",
            **({"run": f"{_number(before.run)} → {_number(outcome.after.run)}"} if before is not None and before.run != outcome.after.run else {}),
            "rows": rows,
        }))


def _words(value: object) -> str:
    return ("да" if value else "нет") if isinstance(value, bool) else _number(value) if isinstance(value, Decimal) else str(value or "—")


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
